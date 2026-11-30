"""Lab reaper heartbeat and fail-closed admission tests, synthetic data only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from app import pdf_job_health as health
from app.pdf_processing import PdfProcessingError, _run_disposable_container, _worker_launch
from scripts import reap_pdf_jobs as reaper


@unittest.skipUnless(sys.platform == "linux", "Linux runtime directory controls")
class HealthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()
        self.directory.chmod(0o700)
        for mock in (
            patch.object(health, "DIRECTORY", self.directory),
            patch.dict(os.environ, {
                "TRAMITIA_PDF_REQUIRE_REAPER": "1",
                "TRAMITIA_PDF_WORKER_BACKEND": "container",
            }),
        ):
            mock.start()
            self.addCleanup(mock.stop)
        self.command, self.env = _worker_launch(50, 200_000)

    def test_missing_stale_future_or_unsafe_heartbeat_denies(self):
        for age in (None, 31, -1):
            with self.subTest(age=age):
                if age is not None:
                    with patch.object(health.time, "monotonic_ns",
                                      return_value=time.monotonic_ns() - age*1_000_000_000):
                        health.publish()
                with patch("app.pdf_processing._run_bounded_worker") as worker:
                    with self.assertRaises(PdfProcessingError) as err:
                        _run_disposable_container(self.command, b"fictional", self.env)
                    self.assertEqual(err.exception.status_code, 503)
                    worker.assert_not_called()
        health.publish()
        (self.directory / "healthy").chmod(0o644)
        with self.assertRaises(RuntimeError):
            health.verify()
        health.invalidate()
        (self.directory / "healthy").symlink_to("/etc/passwd")
        with self.assertRaises(OSError):
            health.verify()

    def test_successful_scan_publishes_and_failed_scan_invalidates(self):
        with patch.object(reaper, "reap_expired", return_value=0):
            self.assertEqual(reaper.main(), 0)
        health.verify()
        with patch.object(reaper, "reap_expired", side_effect=RuntimeError("test")):
            self.assertEqual(reaper.main(), 2)
        with self.assertRaises(FileNotFoundError):
            health.verify()

    def test_prior_job_or_daemon_failure_denies_before_launch(self):
        health.publish()
        for outcome in (
            subprocess.CompletedProcess([], 0, stdout=b"old-job\n"),
            subprocess.TimeoutExpired("docker", 2),
        ):
            with self.subTest(outcome=outcome), patch(
                "app.pdf_processing.subprocess.run", side_effect=[outcome]
            ), patch("app.pdf_processing._run_bounded_worker") as worker:
                with self.assertRaises(PdfProcessingError) as err:
                    _run_disposable_container(self.command, b"fictional", self.env)
                self.assertEqual(err.exception.status_code, 503)
                worker.assert_not_called()

    def test_cleanup_uncertainty_invalidates_until_successful_scan(self):
        health.publish()
        good = subprocess.CompletedProcess([], 0, stdout=b"ok")
        with patch("app.pdf_processing._run_bounded_worker", return_value=good), patch(
            "app.pdf_processing.subprocess.run", side_effect=[
                subprocess.CompletedProcess([], 0, stdout=b""),
                subprocess.CompletedProcess([], 1),
                subprocess.CompletedProcess([], 0, stdout=b"still-present"),
            ]
        ):
            with self.assertRaises(PdfProcessingError) as err:
                _run_disposable_container(self.command, b"fictional", self.env)
            self.assertEqual(err.exception.status_code, 503)
        with self.assertRaises(FileNotFoundError):
            health.verify()
        with patch.object(reaper, "reap_expired", return_value=0):
            self.assertEqual(reaper.main(), 0)
        with patch("app.pdf_processing._run_bounded_worker", return_value=good) as worker, patch(
            "app.pdf_processing.subprocess.run", side_effect=[
                subprocess.CompletedProcess([], 0, stdout=b""),
                subprocess.CompletedProcess([], 0),
                subprocess.CompletedProcess([], 0, stdout=b""),
            ]
        ):
            self.assertIs(_run_disposable_container(self.command, b"fictional", self.env), good)
            worker.assert_called_once()


if __name__ == "__main__":
    unittest.main()
