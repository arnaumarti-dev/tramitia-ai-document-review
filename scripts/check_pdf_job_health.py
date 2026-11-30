"""Read-only, local lab health check. No Docker or PDF data is used."""
import sys
import time

from app import pdf_job_health

# A scan intentionally invalidates the heartbeat while running. Retry once
# to reduce transient alerts; admission remains fail-closed in the meantime.
RETRY_SECONDS = 5


def main():
    for attempt in range(2):
        try:
            pdf_job_health.verify()
        except (OSError, ValueError, RuntimeError):
            if attempt == 0:
                time.sleep(RETRY_SECONDS)
                continue
            print("<3>TRAMITIA_PDF_SUPERVISOR_UNHEALTHY", file=sys.stderr)
            return 2
        print("TRAMITIA_PDF_SUPERVISOR_OK")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
