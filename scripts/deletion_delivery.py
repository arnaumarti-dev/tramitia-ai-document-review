"""Synthetic transactional delivery receipt, independent of the restored DB.

Existing PostgreSQL deletion audit is the transactional source of the event.
This SQLite sink rehearses retry after an uncertain delivery, not a production
outbox dispatcher or independently hosted durable store.
"""
from contextlib import closing
import hashlib
import hmac
import os
from pathlib import Path
import sqlite3
import stat

from scripts import deletion_evidence as evidence


def _connect(path):
    path = Path(path)
    evidence._private_directory(path.parent)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600):
        raise ValueError("Unsafe synthetic delivery store")
    conn = sqlite3.connect(path, timeout=2, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("""CREATE TABLE IF NOT EXISTS receipts (
            backup_digest BLOB NOT NULL,
            event_id INTEGER NOT NULL,
            ciphertext BLOB NOT NULL,
            tag BLOB NOT NULL,
            PRIMARY KEY (backup_digest, event_id)
        )""")
    except Exception:
        conn.close()
        raise
    return conn


def _tag(key, backup_digest, event_id, sealed):
    if (len(key) != 32 or type(event_id) is not int or not 0 < event_id < 2**63
            or not 0 < len(sealed) <= evidence.MAX_RECORD_BYTES):
        raise ValueError("Invalid synthetic receipt")
    return hmac.digest(
        key, b"tramitia-ci-delivery-v1\0" + backup_digest
        + event_id.to_bytes(8, "big") + sealed, "sha256",
    )


def _commit(conn):
    conn.commit()


def deliver(path, backup, event_id, event, key, *, seal, unseal):
    """Insert once; validate a previous committed receipt on retry.

    The caller re-reads the committed source event. No source event is deleted
    or marked delivered. One backup and one source database only.
    """
    digest = hashlib.sha256(backup).digest()
    expected = evidence.encode_event(backup, event)
    if type(event_id) is not int or not 0 < event_id < 2**63 or len(key) != 32:
        raise ValueError("Invalid synthetic delivery identity")
    with closing(_connect(path)) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                """SELECT ciphertext, tag FROM receipts
                   WHERE backup_digest=? AND event_id=?""", (digest, event_id),
            ).fetchone()
            if row is None:
                sealed = seal(expected)
                tag = _tag(key, digest, event_id, sealed)
                # Refuse even a newly supplied ciphertext if it doesn't
                # decode to the exact expected canonical event.
                if unseal(sealed) != expected:
                    raise ValueError("Synthetic event encryption mismatch")
                conn.execute("INSERT INTO receipts VALUES (?,?,?,?)",
                             (digest, event_id, sealed, tag))
            else:
                sealed, tag = row
                if not hmac.compare_digest(_tag(key, digest, event_id, sealed), tag):
                    raise ValueError("Synthetic receipt integrity mismatch")
                if unseal(sealed) != expected:
                    raise ValueError("Synthetic receipt conflicts with source event")
            _commit(conn)
            return sealed
        except BaseException:
            conn.rollback()
            raise
