"""Read-only, tenant-scoped retention rehearsal for fictional local data.

No delete mode, no policy defaults, no API or scheduled job. The operator
chooses explicit cutoffs only to estimate the impact of a hypothetical policy.
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, time, timezone
import json
import os
import sys

import psycopg2


def preview(conn, organization_id: int, reports_before: date, audit_before: date):
    """Count candidates in one consistent, database-enforced read-only transaction.

    The caller must pass a fresh connection, with no pending transaction.
    Historic analyses.created_at is timestamp WITHOUT time zone. Its stored
    wall-clock date is compared directly, not silently reinterpreted as UTC.
    Audit occurred_at is timestamptz; its cutoff is midnight UTC.
    """
    if type(organization_id) is not int or not 1 <= organization_id < 2**63:
        raise ValueError("An explicit positive organization ID is required")
    if type(reports_before) is not date or type(audit_before) is not date:
        raise ValueError("Explicit calendar dates are required")
    report_cutoff = datetime.combine(reports_before, time.min)
    audit_cutoff = datetime.combine(audit_before, time.min, tzinfo=timezone.utc)
    conn.set_session(isolation_level="REPEATABLE READ", readonly=True, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout = '5s'")
            cur.execute("SET LOCAL lock_timeout = '2s'")
            cur.execute("SET LOCAL TIME ZONE 'UTC'")
            cur.execute(
                """SELECT data_type FROM information_schema.columns
                   WHERE table_schema = current_schema()
                     AND table_name = 'analyses' AND column_name = 'created_at'"""
            )
            if cur.fetchone() != ("timestamp without time zone",):
                raise RuntimeError("Unexpected report timestamp schema")
            cur.execute("SELECT 1 FROM organizations WHERE id = %s", (organization_id,))
            if cur.fetchone() is None:
                raise ValueError("Organization not found")
            cur.execute(
                """SELECT COUNT(*) FILTER (WHERE created_at < %s),
                          COUNT(*) FILTER (WHERE created_at IS NULL),
                          COUNT(*) FILTER (WHERE extracted_text IS NOT NULL)
                   FROM analyses WHERE organization_id = %s""",
                (report_cutoff, organization_id),
            )
            reports, unknown_dates, legacy_text = cur.fetchone()
            cur.execute(
                """SELECT COUNT(*) FROM analysis_access_audit
                   WHERE organization_id = %s AND occurred_at < %s""",
                (organization_id, audit_cutoff),
            )
            access = cur.fetchone()[0]
            cur.execute(
                """SELECT COUNT(*) FROM analysis_deletion_audit
                   WHERE organization_id = %s AND occurred_at < %s""",
                (organization_id, audit_cutoff),
            )
            deletion = cur.fetchone()[0]
            return {
                "mode": "read_only_preview",
                "organization_id": organization_id,
                "reports_before_stored_wall_clock": reports_before.isoformat(),
                "audit_before_utc": audit_before.isoformat(),
                "report_candidates": reports,
                "reports_without_date": unknown_dates,
                "reports_with_retained_text": legacy_text,
                "access_event_candidates": access,
                "deletion_event_candidates": deletion,
            }
    finally:
        # Never commit. Also release snapshot and locks on errors.
        conn.rollback()


def _connect_lab():
    # Narrow explicit opt-in. This guard is not a classification of the
    # actual contents; operators must verify that the database is fictional.
    if (os.getenv("TRAMITIA_RETENTION_PREVIEW") != "1"
            or os.getenv("POSTGRES_HOST") not in ("localhost", "127.0.0.1")
            or os.getenv("POSTGRES_DB") != "tramitia_test"
            or os.getenv("POSTGRES_PORT") != "5432"
            or os.getenv("POSTGRES_USER") != "tramitia"
            or not os.getenv("POSTGRES_PASSWORD")):
        raise RuntimeError("Requires explicit disposable local lab database")
    return psycopg2.connect(
        host="127.0.0.1", port=5432, dbname="tramitia_test", user="tramitia",
        password=os.environ["POSTGRES_PASSWORD"], connect_timeout=5,
        application_name="tramitia_retention_preview",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--organization-id", required=True, type=int)
    parser.add_argument("--reports-before", required=True, type=date.fromisoformat)
    parser.add_argument("--audit-before", required=True, type=date.fromisoformat)
    args = parser.parse_args(argv)
    conn = None
    try:
        conn = _connect_lab()
        result = preview(conn, args.organization_id, args.reports_before, args.audit_before)
    except (ValueError, RuntimeError, psycopg2.Error, OSError):
        # No SQL diagnostics, credentials, filenames or document contents.
        print("Retention preview failed; verify lab configuration and scope.", file=sys.stderr)
        return 2
    finally:
        if conn is not None:
            conn.close()
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
