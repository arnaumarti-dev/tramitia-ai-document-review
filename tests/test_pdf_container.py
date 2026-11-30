"""Check container runtime restrictions without any customer files."""
from concurrent.futures import ThreadPoolExecutor
import errno
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from app.pdf_processing import (
    PdfProcessingError, _run_disposable_container, _worker_launch, parse_pdf_document,
)
from scripts.generate_demo_pdf import make_demo_pdf


class ContainerWorkerOptionsTests(unittest.TestCase):
    def test_fail_closed_for_unknown_backend_or_invalid_image(self):
        with patch.dict(os.environ, {"TRAMITIA_PDF_WORKER_BACKEND": "invalid"}):
            with self.assertRaises(Exception) as ctx:
                _worker_launch(50, 200_000)
            self.assertIn("Configuración", str(ctx.exception))
        with patch.dict(os.environ, {
            "TRAMITIA_PDF_WORKER_BACKEND": "container",
            "TRAMITIA_PDF_WORKER_IMAGE": "--privileged",
        }):
            with self.assertRaises(Exception):
                _worker_launch(50, 200_000)

    def test_container_command_has_no_network_mounts_or_secrets(self):
        with patch.dict(os.environ, {
            "TRAMITIA_PDF_WORKER_BACKEND": "container",
            "TRAMITIA_PDF_WORKER_IMAGE": "tramitia-pdf-worker:ci",
            "TRAMITIA_JWT_SECRET": "SECRET-NEVER-EXPOSED",
            "POSTGRES_PASSWORD": "SECRET-NEVER-EXPOSED",
            "DOCKER_HOST": "tcp://remote.example.invalid:2375",
            "DOCKER_CONTEXT": "remote",
        }):
            command, env = _worker_launch(50, 200_000)
        self.assertEqual(command[:3], ["docker", "--host", "unix:///var/run/docker.sock"])
        for expected in (
            "--network=none", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", "--pids-limit=32",
            "--memory=768m", "--memory-swap=768m", "--cpus=1",
            "--user=65534:65534", "--log-driver=none", "--pull=never",
        ):
            self.assertIn(expected, command)
        self.assertEqual(command[-3:], ["tramitia-pdf-worker:ci", "50", "200000"])
        self.assertNotIn("--volume", command)
        self.assertNotIn("--mount", command)
        self.assertNotIn("--privileged", command)
        self.assertNotIn("DOCKER_HOST", env)
        self.assertNotIn("DOCKER_CONTEXT", env)
        self.assertNotIn("TRAMITIA_JWT_SECRET", env)
        self.assertNotIn("POSTGRES_PASSWORD", env)

        name = command[command.index("--name") + 1]
        self.assertRegex(name, r"^tramitia-pdf-job-[0-9a-f]{32}$")
        self.assertIn("org.tramitia.pdf-worker=disposable", command)
        with patch.dict(os.environ, {"TRAMITIA_PDF_WORKER_BACKEND": "container"}):
            second, _ = _worker_launch(50, 200_000)
        self.assertNotEqual(name, second[second.index("--name") + 1])

    def test_cleanup_targets_only_named_job_and_fails_closed_when_unconfirmed(self):
        with patch.dict(os.environ, {"TRAMITIA_PDF_WORKER_BACKEND": "container"}):
            command, env = _worker_launch(50, 200_000)
        name = command[command.index("--name") + 1]
        good = subprocess.CompletedProcess(command, 0, stdout=b"ok")
        for remaining in (b"", (name + "\n").encode()):
            with self.subTest(remaining=remaining), patch(
                "app.pdf_processing._run_bounded_worker", return_value=good
            ), patch("app.pdf_processing.subprocess.run", side_effect=[
                subprocess.CompletedProcess([], 1),  # --rm may already have won
                subprocess.CompletedProcess([], 0, stdout=remaining),
            ]) as docker:
                if remaining:
                    with self.assertRaises(PdfProcessingError) as err:
                        _run_disposable_container(command, b"fictional", env)
                    self.assertEqual(err.exception.status_code, 503)
                else:
                    self.assertIs(_run_disposable_container(command, b"fictional", env), good)
                self.assertEqual(docker.call_args_list[0].args[0],
                                 command[:3] + ["rm", "--force", name])
                self.assertEqual(docker.call_args_list[1].args[0],
                                 command[:3] + ["ps", "--all", "--filter",
                                                "name=^/" + name + "$", "--format", "{{.Names}}"])

    def test_cleanup_attempted_after_worker_failure(self):
        with patch.dict(os.environ, {"TRAMITIA_PDF_WORKER_BACKEND": "container"}):
            command, env = _worker_launch(50, 200_000)
        with patch("app.pdf_processing._run_bounded_worker",
                   side_effect=PdfProcessingError(422, "synthetic timeout")), patch(
            "app.pdf_processing.subprocess.run", side_effect=[
                subprocess.CompletedProcess([], 0),
                subprocess.CompletedProcess([], 0, stdout=b""),
            ]
        ) as docker:
            with self.assertRaises(PdfProcessingError) as err:
                _run_disposable_container(command, b"fictional", env)
            self.assertEqual(err.exception.status_code, 422)
            self.assertEqual(docker.call_count, 2)


@unittest.skipUnless(
    os.environ.get("TRAMITIA_CONTAINER_PDF_TEST") == "1",
    "Needs a locally built disposable Docker worker image",
)
class RealContainerWorkerTests(unittest.TestCase):
    def setUp(self):
        self.original = os.environ.get("TRAMITIA_PDF_WORKER_BACKEND")
        os.environ["TRAMITIA_PDF_WORKER_BACKEND"] = "container"

    def tearDown(self):
        if self.original is None:
            os.environ.pop("TRAMITIA_PDF_WORKER_BACKEND", None)
        else:
            os.environ["TRAMITIA_PDF_WORKER_BACKEND"] = self.original

    def test_fictional_document_really_processed_in_container(self):
        text, count = parse_pdf_document(make_demo_pdf())
        self.assertEqual(count, 1)
        self.assertIn("Solicitud ficticia", text)

    def test_restricted_container_has_no_host_file_and_no_external_network(self):
        # The image contains no app secrets or host mounts. The probe uses
        # only the image's Python runtime, not untrusted PDF content.
        with tempfile.NamedTemporaryFile(prefix="tramitia-host-secret-", delete=True) as sentinel:
            host_file = sentinel.name
            command, environment = _worker_launch(50, 200_000)
            image = os.environ.get("TRAMITIA_PDF_WORKER_IMAGE", "tramitia-pdf-worker:local")
            idx = command.index(image)
            script = (
                "import errno,os,socket,sys;"
                "assert not os.path.exists(sys.argv[1]);"
                "assert 'POSTGRES_PASSWORD' not in os.environ;"
                "s=socket.socket();s.settimeout(1);"
                "code=s.connect_ex(('192.0.2.1',443));"
                "assert code in (errno.ENETUNREACH,errno.EHOSTUNREACH),code;"
                "print('sandbox-probes-pass')"
            )
            command[idx:]=["--entrypoint", "python", image, "-c", script, host_file]
            output = subprocess.run(
                command, input=b"", capture_output=True, check=False,
                timeout=20, env=environment,
            )
            self.assertEqual(output.returncode, 0, output.stderr.decode("utf-8", "replace"))
            self.assertIn(b"sandbox-probes-pass", output.stdout)


    def _probe_command(self, script):
        command, env = _worker_launch(50, 200_000)
        image = command[-3]
        command[-3:] = ["--entrypoint", "python", image, "-I", "-c", script]
        return command, env

    def _matching_names(self, command, env, *, all_containers=True):
        name = command[command.index("--name") + 1]
        flags = ["--all"] if all_containers else []
        return subprocess.check_output(
            command[:3] + ["ps", *flags, "--filter", "name=^/" + name + "$",
                           "--format", "{{.Names}}"],
            env=env, timeout=3,
        ).strip()

    def test_each_document_gets_new_container_and_no_prior_scratch(self):
        script = (
            "from pathlib import Path;import socket,sys;"
            "sys.stdin.buffer.read();"
            "p=Path('/tmp/tramitia-synthetic-job-marker');"
            "assert not p.exists();p.write_text('fictional');"
            "print(socket.gethostname())"
        )
        identities = []
        for _ in range(2):
            command, env = self._probe_command(script)
            result = _run_disposable_container(command, b"fictional", env)
            self.assertEqual(result.returncode, 0)
            identities.append(result.stdout.strip())
            self.assertEqual(self._matching_names(command, env), b"")
        self.assertNotEqual(identities[0], identities[1])
        self.assertTrue(all(identities))

    def test_timeout_removes_actual_running_container(self):
        command, env = self._probe_command(
            "import sys,time;sys.stdin.buffer.read();time.sleep(60)"
        )
        # Observe an actual live container before triggering cleanup. Only
        # this disposable synthetic worker sleeps; no real PDF is used.
        with patch("app.pdf_processing.MAX_WORKER_SECONDS", 8):
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(_run_disposable_container, command, b"fictional", env)
                deadline = time.monotonic() + 6
                seen_running = False
                while time.monotonic() < deadline:
                    if self._matching_names(command, env, all_containers=False):
                        seen_running = True
                        break
                    time.sleep(0.1)
                self.assertTrue(seen_running, "Test did not observe a live container")
                with self.assertRaises(PdfProcessingError) as err:
                    future.result(timeout=20)
                self.assertEqual(err.exception.status_code, 422)
        self.assertEqual(self._matching_names(command, env), b"")
        self.assertEqual(parse_pdf_document(make_demo_pdf())[1], 1)


if __name__ == "__main__":
    unittest.main()
