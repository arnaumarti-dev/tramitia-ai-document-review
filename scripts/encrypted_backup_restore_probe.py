"""CI-only authenticated encrypted PostgreSQL backup/restore rehearsal.

Never use this memory-buffered, synthetic fixture probe for customer backups.
No plaintext dump file, no key reuse, no production or remote destination.
"""
from pathlib import Path
import os
import subprocess
import tempfile

from psycopg2 import sql

from scripts import premerge_backup_restore_probe as fixture

RESTORED_DB = "tramitia_encrypted_restore_ci"
MAX_DUMP_BYTES = 16 * 1024 * 1024
AGE_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C"}


def _run(args, *, data=None, env=AGE_ENV, timeout=30):
    """Suppress tool diagnostics; check exit status before returning bytes."""
    result = subprocess.run(
        args, input=data if data is not None else b"",
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env=env, timeout=timeout, check=True,
    )
    return result.stdout


def _write_private(path, data):
    with path.open("xb") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(data)


def _new_identity(path):
    # age-keygen stdout contains the private key; never print it.
    _write_private(path, _run(["/usr/bin/age-keygen"]))
    recipient = _run(["/usr/bin/age-keygen", "-y", str(path)]).decode("ascii").strip()
    if not recipient.startswith("age1"):
        raise RuntimeError("Unexpected age recipient")
    return recipient


def _encrypt(data, recipient):
    if not 0 < len(data) <= MAX_DUMP_BYTES:
        raise RuntimeError("Synthetic dump size outside rehearsal budget")
    return _run(["/usr/bin/age", "-r", recipient], data=data)


def _decrypt_verified(ciphertext, identity):
    if not 0 < len(ciphertext) <= MAX_DUMP_BYTES + 65536:
        raise RuntimeError("Encrypted rehearsal size outside budget")
    # age streams authenticated chunks but can emit an authenticated prefix
    # before detecting damage at the end. Hold ALL output until exit 0.
    plain = _run(["/usr/bin/age", "-d", "-i", str(identity)], data=ciphertext)
    if not 0 < len(plain) <= MAX_DUMP_BYTES or not plain.startswith(b"PGDMP"):
        raise RuntimeError("Invalid synthetic custom dump")
    return plain


def _postgres(*args, data=None):
    # Fixed local CI PostgreSQL container clients. No mounts, no dump path,
    # no password on the command line, no Docker log driver for dump bytes.
    return _run(
        ["docker", "--host", "unix:///var/run/docker.sock",
         "run", "--rm", "-i", "--network=host", "--log-driver=none",
         "-e", "PGPASSWORD", "postgres:16", *args],
        data=data,
        env={**AGE_ENV, "PGPASSWORD": os.environ["POSTGRES_PASSWORD"]},
        timeout=120,
    )


def restore_verified(ciphertext, identity):
    plain = _decrypt_verified(ciphertext, identity)
    _postgres("pg_restore", "--host=127.0.0.1", "--port=5432",
              "--username=tramitia", "--dbname=" + RESTORED_DB,
              "--exit-on-error", "--no-owner", "--no-acl", data=plain)


def _assert_empty(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT to_regclass('public.analyses'), to_regclass('public.organizations')")
        if cur.fetchone() != (None, None):
            raise RuntimeError("Restore target was modified before authentication")
    conn.rollback()


def main():
    fixture._assert_disposable_ci()
    source = fixture._conn(fixture.SOURCE_DB)
    admin = None
    ids = None
    created = False
    try:
        admin = fixture._conn("postgres")
        admin.autocommit = True
        with admin.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (RESTORED_DB,))
            if cur.fetchone():
                raise RuntimeError("Refusing to overwrite an existing database")
        ids = fixture._fixture(source)
        # Separate temporary locations: only ciphertext is stored in the
        # backup directory. Keys are generated for this disposable drill.
        with tempfile.TemporaryDirectory(prefix="tramitia-age-keys-") as keys, \
                tempfile.TemporaryDirectory(prefix="tramitia-age-backup-") as backups:
            identity = Path(keys) / "identity.txt"
            wrong_identity = Path(keys) / "unrelated.txt"
            recipient = _new_identity(identity)
            _new_identity(wrong_identity)
            plain = _postgres("pg_dump", "--host=127.0.0.1", "--port=5432",
                              "--username=tramitia", "--dbname=" + fixture.SOURCE_DB,
                              "--format=custom")
            encrypted = _encrypt(plain, recipient)
            if not encrypted.startswith(b"age-encryption.org/v1\n"):
                raise RuntimeError("Expected an age encrypted archive")
            backup = Path(backups) / "synthetic.backup.age"
            _write_private(backup, encrypted)
            del plain, encrypted
            ciphertext = backup.read_bytes()
            with admin.cursor() as cur:
                cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(RESTORED_DB)))
                created = True
            target = fixture._conn(RESTORED_DB)
            try:
                # The last-byte change tests failure after partial streaming
                # output. No pg_restore must begin for any invalid archive.
                altered = ciphertext[:-1] + bytes([ciphertext[-1] ^ 1])
                for candidate, key in (
                    (altered, identity), (ciphertext[:-1], identity),
                    (ciphertext, wrong_identity),
                ):
                    try:
                        restore_verified(candidate, key)
                    except subprocess.CalledProcessError:
                        _assert_empty(target)
                    else:
                        raise RuntimeError("Invalid encrypted archive was accepted")
                restore_verified(ciphertext, identity)
                fixture._verify(target)
                target.rollback()
            finally:
                target.close()
        print("CI: encrypted backup restored; tampering, truncation and wrong key rejected")
    finally:
        try:
            if admin is not None:
                try:
                    if created:
                        with admin.cursor() as cur:
                            cur.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(
                                sql.Identifier(RESTORED_DB)
                            ))
                finally:
                    admin.close()
        finally:
            try:
                if ids is not None:
                    org, user, _ = ids
                    with source.cursor() as cur:
                        cur.execute("DELETE FROM analyses WHERE organization_id=%s", (org,))
                        cur.execute("DELETE FROM organizations WHERE id=%s", (org,))
                        cur.execute("DELETE FROM users WHERE id=%s", (user,))
                    source.commit()
            finally:
                source.close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Never render an exception that may embed decrypted subprocess output.
        raise SystemExit("Encrypted synthetic backup rehearsal failed") from None
