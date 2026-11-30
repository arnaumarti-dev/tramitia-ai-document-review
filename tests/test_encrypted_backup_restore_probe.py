"""Synthetic tests: authentication completes before restore is invoked."""
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
