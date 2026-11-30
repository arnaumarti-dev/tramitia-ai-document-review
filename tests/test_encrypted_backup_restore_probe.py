"""Synthetic tests: authentication completes before restore is invoked."""
from pathlib import Path
from datetime import datetime, timezone
import subprocess
import unittest
from unittest.mock import patch

from scripts import encrypted_backup_restore_probe as probe


class EncryptedBackupTests(unittest.TestCase):
    def test_failed_authentication_never_calls_restore(self):
        with patch.object(probe, "_run", side_effect=subprocess.CalledProcessError(
            1, "age", output=b"PGDMP synthetic partial plaintext"
        )), patch.object(probe, "_postgres") as postgres:
            with self.assertRaises(subprocess.CalledProcessError):
                probe.restore_verified(b"fictional ciphertext", Path("test-key"))
            postgres.assert_not_called()

    def test_invalid_plaintext_never_calls_restore(self):
        with patch.object(probe, "_run", return_value=b"not a custom dump"), \
                patch.object(probe, "_postgres") as postgres:
            with self.assertRaises(RuntimeError):
                probe.restore_verified(b"fictional ciphertext", Path("test-key"))
            postgres.assert_not_called()

    def test_validated_dump_goes_only_to_fixed_lab_restore(self):
        with patch.object(probe, "_run", return_value=b"PGDMP synthetic"), \
                patch.object(probe, "_postgres") as postgres:
            probe.restore_verified(b"fictional ciphertext", Path("test-key"))
            postgres.assert_called_once_with(
                "pg_restore", "--host=127.0.0.1", "--port=5432",
                "--username=tramitia", "--dbname=" + probe.RESTORED_DB,
                "--exit-on-error", "--no-owner", "--no-acl", data=b"PGDMP synthetic",
            )


    def test_reconciliation_rejects_mismatched_event_before_sql(self):
        event = (2, 3, 4, "analysis.deleted", datetime.now(timezone.utc))
        with patch.object(probe.fixture, "_assert_disposable_ci"), \
                patch("scripts.encrypted_backup_restore_probe.fixture._conn") as conn:
            target = conn.return_value
            with self.assertRaises(ValueError):
                probe._reconcile_test_deletion(target, event, org=99, actor=3, report=4)
            target.cursor.assert_not_called()

    def test_reconciliation_refuses_wrong_database_or_tenant(self):
        event = (2, 3, 4, "analysis.deleted", datetime.now(timezone.utc))
        for rows in ([("production",)], [(probe.RESTORED_DB,), (99,)]):
            with self.subTest(rows=rows), patch.object(probe.fixture, "_assert_disposable_ci"), \
                    patch("scripts.encrypted_backup_restore_probe.fixture._conn") as conn:
                target = conn.return_value
                cur = target.cursor.return_value.__enter__.return_value
                cur.fetchone.side_effect = rows
                with self.assertRaises(RuntimeError):
                    probe._reconcile_test_deletion(target, event, org=2, actor=3, report=4)
                self.assertFalse(any("DELETE FROM" in c.args[0] for c in cur.execute.call_args_list))
                target.commit.assert_not_called()
                target.rollback.assert_called_once()

    def test_reconciliation_audit_failure_rolls_back_deletion(self):
        event = (2, 3, 4, "analysis.deleted", datetime.now(timezone.utc))
        with patch.object(probe.fixture, "_assert_disposable_ci"), \
                patch("scripts.encrypted_backup_restore_probe.fixture._conn") as conn:
            target = conn.return_value
            cur = target.cursor.return_value.__enter__.return_value
            cur.fetchone.side_effect = [(probe.RESTORED_DB,), (2,)]
            cur.execute.side_effect = [None, None, None, RuntimeError("audit failure")]
            with self.assertRaises(RuntimeError):
                probe._reconcile_test_deletion(target, event, org=2, actor=3, report=4)
            target.rollback.assert_called_once()
            target.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
