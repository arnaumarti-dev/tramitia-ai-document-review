"""File integrity, scope and private persistence for synthetic evidence."""
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
import sys
import tempfile
import unittest

from scripts import deletion_evidence as evidence

BACKUP = b"synthetic encrypted archive"
EVENT = (2, 3, 4, "analysis.deleted", datetime(2026, 11, 30, tzinfo=timezone.utc))


class EvidenceTests(unittest.TestCase):
    def test_roundtrip_and_scope(self):
        raw = evidence.encode_event(BACKUP, EVENT)
        self.assertEqual(evidence.decode_event(BACKUP, raw), EVENT)
        for backup, payload in (
            (b"other backup", raw),
            (BACKUP, raw.replace(b'"event_count":1', b'"event_count":0')),
            (BACKUP, raw[:-1]),
            (BACKUP, raw.replace(b'"analysis.deleted"', b'"analysis.viewed"')),
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    evidence.decode_event(backup, payload)

    def test_checkpoint_rejects_tamper_truncation_wrong_backup_or_key(self):
        key = secrets.token_bytes(32)
        sealed = b"synthetic sealed record"
        tag = evidence.checkpoint(BACKUP, sealed, key)
        evidence.verify_checkpoint(BACKUP, sealed, key, tag)
        for backup, record, secret, checkpoint in (
            (BACKUP, sealed[:-1], key, tag),
            (BACKUP, sealed + b"x", key, tag),
            (b"other backup", sealed, key, tag),
            (BACKUP, sealed, secrets.token_bytes(32), tag),
            (BACKUP, sealed, key, tag[:-1]),
            (BACKUP, sealed, key, bytes([tag[0] ^ 1]) + tag[1:]),
        ):
            with self.assertRaises(ValueError):
                evidence.verify_checkpoint(backup, record, secret, checkpoint)

    @unittest.skipUnless(sys.platform == "linux", "Linux file controls")
    def test_private_files_are_reopened_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp).resolve()
            path = directory / "journal"
            evidence.write_private(path, b"sealed record")
            self.assertEqual(evidence.read_private(path), b"sealed record")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                evidence.write_private(path, b"replacement")
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                evidence.read_private(path)
            path.unlink()
            path.symlink_to("/etc/passwd")
            with self.assertRaises(OSError):
                evidence.read_private(path)
            path.unlink()
            with self.assertRaises(FileNotFoundError):
                evidence.read_private(path)


if __name__ == "__main__":
    unittest.main()
