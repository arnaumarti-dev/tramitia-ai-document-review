"""Synthetic tests of the independent Docker cleanup policy."""
from datetime import datetime, timedelta, timezone
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from scripts import reap_pdf_jobs as reaper
from app.pdf_processing import _worker_launch

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)
ID = "a" * 64
NAME = "tramitia-pdf-job-" + "b" * 32
OLD = (NOW - timedelta(seconds=61)).isoformat()
YOUNG = (NOW - timedelta(seconds=10)).isoformat()


class CleanupPolicyTests(unittest.TestCase):
    def test_expired_exact_id_removed_and_verified(self):
        with patch.object(reaper, "_docker", side_effect=[
            ID + "|" + NAME, f"{ID}|/{NAME}|{OLD}|disposable", ID, "",
        ]) as docker:
            self.assertEqual(reaper.reap_expired(now=NOW), 1)
            self.assertEqual(docker.call_args_list[2].args, ("rm", "--force", ID))
            self.assertIn("id=" + ID, docker.call_args_list[3].args)

    def test_recent_and_unrelated_jobs_not_removed(self):
        with patch.object(reaper, "_docker", side_effect=[
            ID + "|" + NAME + "\n" + "c"*64 + "|unrelated-service",
            f"{ID}|/{NAME}|{YOUNG}|disposable",
        ]) as docker:
            self.assertEqual(reaper.reap_expired(now=NOW), 0)
            self.assertEqual(docker.call_count, 2)

    def test_failed_or_uncertain_cleanup_is_not_success(self):
        for responses in (
            [ID + "|" + NAME, f"{ID}|/{NAME}|{OLD}|wrong"],
            [ID + "|" + NAME, f"{ID}|/{NAME}|{OLD}|disposable", "", ID],
            [subprocess.TimeoutExpired("docker", 3)],
        ):
            with self.subTest(responses=responses), patch.object(
                reaper, "_docker", side_effect=responses
            ):
                self.assertEqual(reaper.main(), 2) if len(responses) == 1 else None
                if len(responses) > 1:
                    with self.assertRaises(RuntimeError):
                        reaper.reap_expired(now=NOW)

    def test_normal_auto_removal_race(self):
        with patch.object(reaper, "_docker", side_effect=[
            ID + "|" + NAME, subprocess.CalledProcessError(1, "inspect"), "",
        ]):
            self.assertEqual(reaper.reap_expired(now=NOW), 0)


@unittest.skipUnless(
    sys.platform == "linux" and os.getenv("TRAMITIA_CONTAINER_PDF_TEST") == "1",
    "Dedicated Docker CI runner required",
)
class RealOrphanCleanupTests(unittest.TestCase):
    def test_independent_reaper_after_launcher_sigkill(self):
        # A synthetic launcher creates two detached, restricted workers.
        # Neither has actual customer input. Kill the launcher, not Docker.
        with patch.dict(os.environ, {"TRAMITIA_PDF_WORKER_BACKEND": "container"}):
            command, _ = _worker_launch(50, 200_000)
        name = command[command.index("--name") + 1]
        image = command[-3]
        command[command.index("--interactive")] = "--detach"
        command[-3:] = ["--entrypoint", "python", image, "-I", "-c",
                        "import time;time.sleep(120)"]
        other_name = "tramitia-ci-unrelated-" + name[-32:]
        other = command.copy()
        other[other.index("--name") + 1] = other_name
        launcher = None
        try:
            launcher = subprocess.Popen(
                [sys.executable, "-c",
                 "import json,subprocess,sys,time;"
                 "subprocess.run(json.loads(sys.argv[1]),check=True,stdout=subprocess.DEVNULL);"
                 "time.sleep(120)",
                 __import__("json").dumps(command)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(other, check=True, stdout=subprocess.DEVNULL, timeout=10)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if any(n == name for _, n in reaper._list_jobs()):
                    break
                time.sleep(0.1)
            else:
                self.fail("Synthetic worker did not start")
            self.assertIsNone(launcher.poll())
            launcher.send_signal(signal.SIGKILL)
            launcher.wait(timeout=5)
            self.assertEqual(launcher.returncode, -signal.SIGKILL)
            # Advance only the injected policy clock, not the host clock.
            # The actual Docker worker is running and actually removed.
            self.assertTrue(any(n == name for _, n in reaper._list_jobs()))
            self.assertGreaterEqual(
                reaper.reap_expired(now=datetime.now(timezone.utc) + timedelta(seconds=61)), 1
            )
            self.assertFalse(any(n == name for _, n in reaper._list_jobs()))
            self.assertEqual(
                subprocess.check_output(command[:3] + ["inspect", "--format",
                    "{{.State.Running}}", other_name], timeout=3).strip(), b"true"
            )
        finally:
            if launcher is not None and launcher.poll() is None:
                launcher.kill()
                launcher.wait(timeout=5)
            for target in (name, other_name):
                subprocess.run(command[:3] + ["rm", "--force", target],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=5, check=False)


if __name__ == "__main__":
    unittest.main()
