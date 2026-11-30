"""Retention rehearsal: database read-only enforcement and tenant boundaries."""
from datetime import date, datetime, timezone
from contextlib import redirect_stderr, redirect_stdout
import io
import os
import unittest
from unittest.mock import patch
import uuid

import psycopg2

from app.db import get_conn
from scripts import retention_preview as retention

CUTOFF = date(2026, 1, 1)


class RetentionUnitTests(unittest.TestCase):
    def test_explicit_scope_and_rollback(self):
        with patch("scripts.retention_preview.psycopg2.connect") as connect:
            conn = connect.return_value
            cur = conn.cursor.return_value.__enter__.return_value
            cur.fetchone.side_effect = [
                ("timestamp without time zone",), (1,), (2, 1, 3), (4,), (5,)
            ]
            result = retention.preview(conn, 42, CUTOFF, CUTOFF)
            self.assertEqual(result["report_candidates"], 2)
            self.assertEqual(result["reports_without_date"], 1)
            self.assertEqual(result["reports_with_retained_text"], 3)
            self.assertEqual(result["access_event_candidates"], 4)
            self.assertEqual(result["deletion_event_candidates"], 5)
            conn.set_session.assert_called_once_with(
                isolation_level="REPEATABLE READ", readonly=True, autocommit=False
            )
            for call in cur.execute.call_args_list[-3:]:
                self.assertIn("organization_id = %s", call.args[0])
                self.assertNotIn("DELETE FROM", call.args[0])
                self.assertNotIn("filename", call.args[0])
                self.assertIn(42, call.args[1])
            conn.rollback.assert_called_once()
            conn.commit.assert_not_called()

    def test_unknown_organization_and_error_rollback(self):
        with patch("scripts.retention_preview.psycopg2.connect") as connect:
            conn = connect.return_value
            cur = conn.cursor.return_value.__enter__.return_value
            cur.fetchone.side_effect = [("timestamp without time zone",), None]
            with self.assertRaises(ValueError):
                retention.preview(conn, 42, CUTOFF, CUTOFF)
            conn.rollback.assert_called_once()
            conn.commit.assert_not_called()

    def test_guard_does_not_connect_to_unapproved_database(self):
        with patch.dict(os.environ, {"TRAMITIA_RETENTION_PREVIEW": "1",
            "POSTGRES_HOST": "remote.example.invalid", "POSTGRES_DB": "tramitia_test",
            "POSTGRES_PORT": "5432", "POSTGRES_USER": "tramitia",
            "POSTGRES_PASSWORD": "fictional-secret"}, clear=True), patch(
                "scripts.retention_preview.psycopg2.connect"
            ) as connect:
            with self.assertRaises(RuntimeError):
                retention._connect_lab()
            connect.assert_not_called()

    def test_error_output_does_not_leak_details(self):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(retention, "_connect_lab", side_effect=RuntimeError("FICTIONAL_SECRET")), \
                redirect_stdout(out), redirect_stderr(err):
            code = retention.main(["--organization-id", "42",
                "--reports-before", "2026-01-01", "--audit-before", "2026-01-01"])
        self.assertEqual(code, 2)
        self.assertEqual(out.getvalue(), "")
        self.assertNotIn("FICTIONAL_SECRET", err.getvalue())


@unittest.skipUnless(os.getenv("TRAMITIA_TEST_POSTGRES") == "1", "Requires disposable test PostgreSQL")
class RetentionPostgresTests(unittest.TestCase):
    def test_real_counts_boundary_isolation_and_no_changes(self):
        if (os.getenv("POSTGRES_DB") != "tramitia_test"
                or os.getenv("POSTGRES_HOST") not in ("localhost", "127.0.0.1")):
            self.fail("Refusing fixture outside local disposable database")
        conn = get_conn()
        orgs = []
        try:
            with conn.cursor() as cur:
                for _ in range(2):
                    cur.execute("INSERT INTO organizations (slug,name) VALUES (%s,%s) RETURNING id",
                                ("retention-" + uuid.uuid4().hex, "Fictional retention"))
                    orgs.append(cur.fetchone()[0])
                for org in orgs:
                    for when, text in (
                        (datetime(2025, 12, 31, 23, 59, 59), "FICTIONAL_TEXT"),
                        (datetime(2026, 1, 1), None), (None, None),
                    ):
                        cur.execute(
                            """INSERT INTO analyses (organization_id,filename,created_at,extracted_text)
                               VALUES (%s,'fictional.pdf',%s,%s) RETURNING id""",
                            (org, when, text),
                        )
                        report = cur.fetchone()[0]
                        if when is not None:
                            stamp = when.replace(tzinfo=timezone.utc)
                            cur.execute(
                                """INSERT INTO analysis_access_audit
                                   (organization_id,actor_user_id,analysis_id,action,occurred_at)
                                   VALUES (%s,1,%s,'analysis.viewed',%s)""", (org, report, stamp),
                            )
                            cur.execute(
                                """INSERT INTO analysis_deletion_audit
                                   (organization_id,actor_user_id,analysis_id,occurred_at)
                                   VALUES (%s,1,%s,%s)""", (org, report, stamp),
                            )
            conn.commit()
            reader = get_conn()
            try:
                result = retention.preview(reader, orgs[0], CUTOFF, CUTOFF)
                self.assertEqual(result["report_candidates"], 1)
                self.assertEqual(result["reports_without_date"], 1)
                self.assertEqual(result["reports_with_retained_text"], 1)
                self.assertEqual(result["access_event_candidates"], 1)
                self.assertEqual(result["deletion_event_candidates"], 1)
                self.assertNotIn("FICTIONAL_TEXT", str(result))
                with reader.cursor() as cur:
                    cur.execute("SHOW transaction_read_only")
                    self.assertEqual(cur.fetchone()[0], "on")
                    with self.assertRaises(psycopg2.errors.ReadOnlySqlTransaction):
                        cur.execute("DELETE FROM analyses WHERE organization_id=%s", (orgs[0],))
                reader.rollback()
            finally:
                reader.close()
            with conn.cursor() as cur:
                for table, expected in (("analyses", 6), ("analysis_access_audit", 4),
                                        ("analysis_deletion_audit", 4)):
                    # Fixed table list only. Check both tenants remain intact.
                    cur.execute("SELECT COUNT(*) FROM " + table + " WHERE organization_id=ANY(%s)", (orgs,))
                    self.assertEqual(cur.fetchone()[0], expected)
        finally:
            conn.rollback()
            if orgs:
                with conn.cursor() as cur:
                    cur.execute("DELETE FROM analyses WHERE organization_id=ANY(%s)", (orgs,))
                    cur.execute("DELETE FROM organizations WHERE id=ANY(%s)", (orgs,))
                conn.commit()
            conn.close()


if __name__ == "__main__":
    unittest.main()
