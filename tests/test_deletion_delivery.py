"""Real SQLite transaction retry tests; stub encryption only for unit fixtures."""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import deletion_delivery as delivery

BACKUP = b"fictional encrypted backup"
EVENT = (2, 3, 4, "analysis.deleted", datetime(2026, 11, 30, tzinfo=timezone.utc))
KEY = b"k" * 32


@unittest.skipUnless(sys.platform == "linux", "Linux private file controls")
class DeliveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name).resolve() / "receipt.sqlite3"

    def deliver(self, event=EVENT):
        # Deliberately fake crypto in unit tests. CI integration invokes age.
        return delivery.deliver(
            self.path, BACKUP, 7, event, KEY,
            seal=lambda data: b"stub:" + data, unseal=lambda data: data[5:],
        )

    def count(self):
        with sqlite3.connect(self.path) as conn:
            return conn.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]

    def test_interruption_before_commit_rolls_back(self):
        with patch.object(delivery, "_commit", side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):
                self.deliver()
        self.assertEqual(self.count(), 0)
        self.deliver()
        self.assertEqual(self.count(), 1)

    def test_lost_ack_after_commit_reuses_receipt(self):
        def commit_then_fail(conn):
            conn.commit()
            raise RuntimeError("lost confirmation")

        with patch.object(delivery, "_commit", side_effect=commit_then_fail):
            with self.assertRaises(RuntimeError):
                self.deliver()
        self.assertEqual(self.count(), 1)
        first = self.deliver()
        self.assertEqual(self.deliver(), first)
        self.assertEqual(self.count(), 1)

    def test_conflicting_event_and_tampered_receipt_refused(self):
        self.deliver()
        with self.assertRaises(ValueError):
            self.deliver(event=(2, 3, 99, EVENT[3], EVENT[4]))
        with sqlite3.connect(self.path) as conn:
            conn.execute("UPDATE receipts SET ciphertext=?", (b"tampered",))
        with self.assertRaises(ValueError):
            self.deliver()
        self.assertEqual(self.count(), 1)


if __name__ == "__main__":
    unittest.main()
