"""Lab-only admission signal for the independent PDF lifecycle supervisor.

The trusted host broker and reaper share a private runtime directory. A
heartbeat is evidence of a recent successful scan, not proof of isolation.
"""
import os
from pathlib import Path
import stat
import tempfile
import time

DIRECTORY = Path("/run/tramitia-pdf-health")
MAX_HEARTBEAT_AGE = 30


def required():
    value = os.getenv("TRAMITIA_PDF_REQUIRE_REAPER", "0")
    if value not in ("0", "1"):
        raise RuntimeError("Invalid reaper requirement")
    return value == "1"


def _directory():
    info = DIRECTORY.lstat()
    if (DIRECTORY.resolve(strict=True) != DIRECTORY
            or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise RuntimeError("Unsafe PDF reaper state directory")
    return DIRECTORY


def invalidate():
    (_directory() / "healthy").unlink(missing_ok=True)


def publish():
    directory = _directory()
    # Atomic replacement; incomplete writes must never be treated as healthy.
    path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="ascii", dir=directory, delete=False,
        ) as handle:
            path = Path(handle.name)
            handle.write(str(time.monotonic_ns()) + "\n")
        os.replace(path, directory / "healthy")
    finally:
        if path is not None:
            path.unlink(missing_ok=True)


def verify():
    directory = _directory()
    # No symlink following or blocking on a FIFO. Never read arbitrary files.
    fd = os.open(directory / "healthy", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise RuntimeError("Unsafe PDF reaper heartbeat")
        raw = os.read(fd, 64)
    finally:
        os.close(fd)
    if not raw.endswith(b"\n") or not raw[:-1].isdigit():
        raise RuntimeError("Invalid PDF reaper heartbeat")
    age = time.monotonic_ns() - int(raw)
    if not 0 <= age <= MAX_HEARTBEAT_AGE * 1_000_000_000:
        raise RuntimeError("Expired PDF reaper heartbeat")
