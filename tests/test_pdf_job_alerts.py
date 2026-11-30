"""Synthetic checks of local alert vocabulary and independent monitor."""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
import subprocess
import unittest
from unittest.mock import patch

from app.pdf_processing import PdfProcessingError, _run_disposable_container, _worker_launch
from scripts import check_pdf_job_health as monitor
from scripts import reap_pdf_jobs as reaper

SECRET = "FICTIONAL_PDF_DO_NOT_LOG"


class LocalAlertTests(unittest.TestCase):
    def test_monitor_reports_failure_without_details(self):
        err = io.StringIO()
        with patch.object(monitor.pdf_job_health, "verify",
                          side_effect=RuntimeError(SECRET)), patch.object(
            monitor.time, "sleep"
        ) as sleep, redirect_stderr(err):
            self.assertEqual(monitor.main(), 2)
        sleep.assert_called_once_with(5)
        self.assertEqual(err.getvalue(), "<3>TRAMITIA_PDF_SUPERVISOR_UNHEALTHY\n")

    def test_monitor_retries_and_accepts_recovery(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(monitor.pdf_job_health, "verify",
                          side_effect=[FileNotFoundError(SECRET), None]), patch.object(
            monitor.time, "sleep"
        ), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(monitor.main(), 0)
        self.assertEqual(out.getvalue(), "TRAMITIA_PDF_SUPERVISOR_OK\n")
        self.assertEqual(err.getvalue(), "")

    def test_reaper_failure_and_removal_events_are_sanitized(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {"TRAMITIA_PDF_REQUIRE_REAPER": "0"}), \
                patch.object(reaper, "reap_expired", side_effect=[RuntimeError(SECRET), 1]), \
                redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(reaper.main(), 2)
            self.assertEqual(reaper.main(), 0)
        self.assertEqual(err.getvalue(), "<3>TRAMITIA_PDF_REAPER_FAILED\n")
        self.assertEqual(out.getvalue(), "<4>TRAMITIA_PDF_EXPIRED_JOBS_REMOVED count=1\n")

    def test_broker_admission_logs_fixed_reason_only(self):
        with patch.dict(os.environ, {"TRAMITIA_PDF_WORKER_BACKEND": "container",
                                     "TRAMITIA_PDF_REQUIRE_REAPER": "1"}):
            command, env = _worker_launch(50, 200_000)
            with patch("app.pdf_job_health.verify", side_effect=RuntimeError(SECRET)), \
                    self.assertLogs("app.pdf_processing", level="WARNING") as logs:
                with self.assertRaises(PdfProcessingError):
                    _run_disposable_container(command, SECRET.encode(), env)
        self.assertEqual(logs.output, [
            "WARNING:app.pdf_processing:TRAMITIA_PDF_ADMISSION_DENIED reason=supervisor_health"
        ])

    def test_uncertain_cleanup_logs_fixed_event_only(self):
        with patch.dict(os.environ, {"TRAMITIA_PDF_WORKER_BACKEND": "container",
                                     "TRAMITIA_PDF_REQUIRE_REAPER": "0"}):
            command, env = _worker_launch(50, 200_000)
            with patch("app.pdf_processing._run_bounded_worker",
                       return_value=subprocess.CompletedProcess([], 0, stdout=b"ok")), \
                    patch("app.pdf_processing.subprocess.run",
                          side_effect=RuntimeError(SECRET)), \
                    self.assertLogs("app.pdf_processing", level="ERROR") as logs:
                with self.assertRaises(PdfProcessingError):
                    _run_disposable_container(command, SECRET.encode(), env)
        self.assertEqual(logs.output, [
            "ERROR:app.pdf_processing:TRAMITIA_PDF_CLEANUP_UNCONFIRMED"
        ])


if __name__ == "__main__":
    unittest.main()
