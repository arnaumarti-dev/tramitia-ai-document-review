"""Sealed deletion evidence for the synthetic, offline restore drill.

This is NOT a durable production deletion ledger or a general replay API.
The checkpoint must be kept in an independently trusted location; a rollback
of both the journal and its checkpoint is not detected by this scheme.
"""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import stat

MAX_RECORD_BYTES = 65536
CONTEXT = b"tramitia-ci-deletion-evidence-v1\0"


def _private_directory(path):
    path = Path(path)
    info = path.lstat()
    if (path.resolve(strict=True) != path or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("Unsafe synthetic evidence directory")
    return path


def write_private(path, data):
    path = Path(path)
    _private_directory(path.parent)
    if not 0 < len(data) <= MAX_RECORD_BYTES:
        raise ValueError("Invalid evidence length")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    # Also persist the directory entry, where supported.
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def read_private(path):
    path = Path(path)
    _private_directory(path.parent)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600
                or not 0 < info.st_size <= MAX_RECORD_BYTES):
            raise ValueError("Unsafe synthetic evidence file")
        data = handle.read(MAX_RECORD_BYTES + 1)
    if not 0 < len(data) <= MAX_RECORD_BYTES:
        raise ValueError("Invalid evidence length")
    return data


def _digest(backup):
    return hashlib.sha256(backup).hexdigest()


def encode_event(backup, event):
    org, actor, report, action, when = event
    if (any(type(i) is not int or not 0 < i < 2**63 for i in (org, actor, report))
            or action != "analysis.deleted"
            or not isinstance(when, datetime) or when.tzinfo is None):
        raise ValueError("Invalid synthetic event")
    return json.dumps({
        "version": 1, "backup_sha256": _digest(backup), "event_count": 1,
        "event": [org, actor, report, action, when.astimezone(timezone.utc).isoformat()],
    }, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def checkpoint(backup, sealed, key):
    if len(key) != 32 or not 0 < len(sealed) <= MAX_RECORD_BYTES:
        raise ValueError("Invalid checkpoint input")
    return hmac.digest(key, CONTEXT + hashlib.sha256(backup).digest() + sealed, "sha256")


def verify_checkpoint(backup, sealed, key, expected):
    if len(expected) != 32 or not hmac.compare_digest(
        checkpoint(backup, sealed, key), expected
    ):
        raise ValueError("Synthetic evidence checkpoint mismatch")


def decode_event(backup, plaintext):
    if not 0 < len(plaintext) <= MAX_RECORD_BYTES:
        raise ValueError("Invalid synthetic evidence length")
    doc = json.loads(plaintext)
    if (type(doc) is not dict or set(doc) != {"version", "backup_sha256", "event_count", "event"}
            or type(doc["version"]) is not int or doc["version"] != 1
            or type(doc["event_count"]) is not int or doc["event_count"] != 1
            or doc["backup_sha256"] != _digest(backup)
            or type(doc["event"]) is not list or len(doc["event"]) != 5):
        raise ValueError("Unexpected synthetic evidence")
    org, actor, report, action, timestamp = doc["event"]
    if not isinstance(timestamp, str):
        raise ValueError("Invalid timestamp")
    event = (org, actor, report, action, datetime.fromisoformat(timestamp))
    # Require exact canonical representation: rejects extra keys, duplicate
    # keys, alternate encodings and invalid scope/timestamps.
    if encode_event(backup, event) != plaintext:
        raise ValueError("Noncanonical synthetic evidence")
    return event
