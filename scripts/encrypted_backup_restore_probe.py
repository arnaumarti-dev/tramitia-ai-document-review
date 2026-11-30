"""CI-only authenticated encrypted PostgreSQL backup/restore rehearsal.

Never use this memory-buffered, synthetic fixture probe for customer backups.
No plaintext dump file, no key reuse, no production or remote destination.
"""
from pathlib import Path
import os
import secrets
import subprocess
import tempfile

from psycopg2 import sql

from scripts import premerge_backup_restore_probe as fixture
from scripts import deletion_evidence as evidence
from scripts import deletion_delivery as delivery
from app.repository import delete_analysis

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


def _load_sealed_event(backup, journal_path, checkpoint_path, key_path, identity):
    # Check protected reference before attempting to decrypt. The independent
    # checkpoint is deliberately not restored from the database backup.
    sealed = evidence.read_private(journal_path)
    expected = evidence.read_private(checkpoint_path)
    key = evidence.read_private(key_path)
    evidence.verify_checkpoint(backup, sealed, key, expected)
    plain = _run(["/usr/bin/age", "-d", "-i", str(identity)], data=sealed)
    return evidence.decode_event(backup, plain)


def _extra_fixtures(conn, org):
    """Two additional synthetic reports: one to delete, one in another tenant."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO organizations (slug,name) VALUES (%s,%s) RETURNING id",
                ("encrypted-restore-other-fictional", "Fictional other tenant"),
            )
            other = cur.fetchone()[0]
            reports = []
            for scope in (org, other):
                cur.execute(
                    """INSERT INTO analyses (organization_id,filename,pages,chars,
                       document_type,score,status,summary,findings_json)
                       VALUES (%s,'fictional-reconciliation.pdf',1,5,
                               'subsidy_application',85,'REVISAR','Fictional','[]'::jsonb)
                       RETURNING id""", (scope,),
                )
                reports.append(cur.fetchone()[0])
        conn.commit()
        return other, reports[0], reports[1]
    except Exception:
        conn.rollback()
        raise


def _read_test_deletion(source, org, actor, report):
    # Re-read the committed transaction on every delivery attempt. This
    # synthetic scope is explicit; no high-water cursor or event purging.
    with source.cursor() as cur:
        cur.execute(
            """SELECT id,organization_id,actor_user_id,analysis_id,action,occurred_at
               FROM analysis_deletion_audit
               WHERE organization_id=%s AND analysis_id=%s""", (org, report),
        )
        events = cur.fetchall()
        if len(events) != 1 or events[0][1:5] != (org, actor, report, "analysis.deleted"):
            raise RuntimeError("Missing or ambiguous synthetic deletion evidence")
        event_id, *event = events[0]
    source.rollback()
    return event_id, tuple(event)


def _reconcile_test_deletion(target, event, *, org, actor, report):
    """Rehearse one KNOWN fixture deletion; not a production replay engine.

    Never accept a file of arbitrary deletion commands. The event originates
    in the still-live synthetic source DB and must match the expected tuple.
    No assumption of completeness, signature or globally stable IDs is made.
    """
    fixture._assert_disposable_ci()
    if (len(event) != 5 or event[:4] != (org, actor, report, "analysis.deleted")
            or event[4] is None or event[4].tzinfo is None):
        raise ValueError("Unexpected synthetic deletion event")
    try:
        with target.cursor() as cur:
            cur.execute("SELECT current_database()")
            if cur.fetchone() != (RESTORED_DB,):
                raise RuntimeError("Reconciliation requires the disposable restore")
            cur.execute("SELECT organization_id FROM analyses WHERE id=%s FOR UPDATE", (report,))
            present = cur.fetchone()
            if present is not None and present != (org,):
                raise RuntimeError("Report identity belongs to a different tenant")
            cur.execute(
                """DELETE FROM analyses WHERE id=%s AND organization_id=%s""",
                (report, org),
            )
            # Preserve the event's original timestamp and actor, not a new
            # administrative deletion time. Reapplying this one event is
            # idempotent on this exclusive, offline test database.
            cur.execute(
                """INSERT INTO analysis_deletion_audit
                   (organization_id,actor_user_id,analysis_id,action,occurred_at)
                   SELECT %s,%s,%s,%s,%s WHERE NOT EXISTS (
                     SELECT 1 FROM analysis_deletion_audit
                     WHERE organization_id=%s AND actor_user_id=%s
                     AND analysis_id=%s AND action=%s AND occurred_at=%s
                   )""", tuple(event) * 2,
            )
        target.commit()
    except Exception:
        target.rollback()
        raise


def _assert_reconciled(target, event, org, report, control, other, other_report):
    with target.cursor() as cur:
        for scope, identity, expected in (
            (org, report, 0), (org, control, 1), (other, other_report, 1),
        ):
            cur.execute(
                "SELECT COUNT(*) FROM analyses WHERE organization_id=%s AND id=%s",
                (scope, identity),
            )
            if cur.fetchone() != (expected,):
                raise RuntimeError("Reconciliation changed the wrong report")
        cur.execute(
            """SELECT COUNT(*) FROM analysis_deletion_audit
               WHERE organization_id=%s AND actor_user_id=%s
                 AND analysis_id=%s AND action=%s AND occurred_at=%s""",
            event,
        )
        if cur.fetchone() != (1,):
            raise RuntimeError("Reconciliation evidence missing or duplicated")
    target.rollback()


def main():
    fixture._assert_disposable_ci()
    source = fixture._conn(fixture.SOURCE_DB)
    admin = None
    ids = None
    extra = None
    created = False
    try:
        admin = fixture._conn("postgres")
        admin.autocommit = True
        with admin.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (RESTORED_DB,))
            if cur.fetchone():
                raise RuntimeError("Refusing to overwrite an existing database")
        ids = fixture._fixture(source)
        org, actor, control = ids
        extra = _extra_fixtures(source, org)
        other, report, other_report = extra
        # Separate temporary locations: only ciphertext is stored in the
        # backup directory. Keys are generated for this disposable drill.
        with tempfile.TemporaryDirectory(prefix="tramitia-age-keys-") as keys, \
                tempfile.TemporaryDirectory(prefix="tramitia-age-backup-") as backups, \
                tempfile.TemporaryDirectory(prefix="tramitia-deletion-journal-") as journal_dir, \
                tempfile.TemporaryDirectory(prefix="tramitia-deletion-checkpoint-") as checkpoint_dir:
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
            if not delete_analysis(report, org, actor):
                raise RuntimeError("Synthetic deletion did not succeed")
            event_id, event = _read_test_deletion(source, org, actor, report)
            journal_path = Path(journal_dir) / "deletion.age"
            checkpoint_path = Path(checkpoint_dir) / "checkpoint.mac"
            key_path = Path(keys) / "checkpoint.key"
            key = secrets.token_bytes(32)
            sink_path = Path(journal_dir) / "delivery.sqlite3"

            def seal(raw):
                return _run(["/usr/bin/age", "-r", recipient], data=raw)

            def unseal(raw):
                return _run(["/usr/bin/age", "-d", "-i", str(identity)], data=raw)

            def unavailable(_raw):
                raise RuntimeError("Synthetic external delivery interruption")

            try:
                delivery.deliver(sink_path, ciphertext, event_id, event, key,
                                 seal=unavailable, unseal=unseal)
            except RuntimeError as exc:
                if str(exc) != "Synthetic external delivery interruption":
                    raise
            else:
                raise RuntimeError("Expected failed delivery")
            # No deletion is retried: the committed audit row survives.
            reread_id, reread_event = _read_test_deletion(source, org, actor, report)
            if (reread_id, reread_event) != (event_id, event):
                raise RuntimeError("Source event lost after delivery interruption")
            sealed = delivery.deliver(sink_path, ciphertext, reread_id, reread_event,
                                      key, seal=seal, unseal=unseal)
            if delivery.deliver(sink_path, ciphertext, reread_id, reread_event,
                                key, seal=unavailable, unseal=unseal) != sealed:
                raise RuntimeError("Duplicate delivery did not reuse committed receipt")
            evidence.write_private(journal_path, sealed)
            evidence.write_private(checkpoint_path, evidence.checkpoint(ciphertext, sealed, key))
            evidence.write_private(key_path, key)
            del event, sealed, key
            # Reopen the files, not a retained in-memory deletion tuple.
            # Negative checks are done before any restoration.
            for altered_backup in (ciphertext[:-1], ciphertext + b"wrong-backup"):
                try:
                    _load_sealed_event(altered_backup, journal_path, checkpoint_path,
                                       key_path, identity)
                except ValueError:
                    pass
                else:
                    raise RuntimeError("Evidence accepted for wrong backup")
            event = _load_sealed_event(ciphertext, journal_path, checkpoint_path,
                                       key_path, identity)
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
                # Prove the old backup actually resurrects the deleted fixture.
                with target.cursor() as cur:
                    cur.execute("SELECT 1 FROM analyses WHERE id=%s AND organization_id=%s",
                                (report, org))
                    if cur.fetchone() != (1,):
                        raise RuntimeError("Expected deleted fixture in historical backup")
                target.rollback()
                for _ in range(2):
                    _reconcile_test_deletion(target, event, org=org, actor=actor, report=report)
                    _assert_reconciled(target, event, org, report, control, other, other_report)
            finally:
                target.close()
        print("CI: encrypted backup restored; tampering, truncation and wrong key rejected")
        print("CI: interrupted delivery retried from committed audit without duplication")
        print("CI: sealed deletion evidence reopened and bound to the encrypted backup")
        print("CI: post-backup deletion reconciled twice; other reports and tenant preserved")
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
                        if extra is not None:
                            cur.execute("DELETE FROM analyses WHERE organization_id=%s", (extra[0],))
                            cur.execute("DELETE FROM organizations WHERE id=%s", (extra[0],))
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
