"""Independent, fixed-scope cleanup of expired PDF jobs on a dedicated LAB daemon.

No PDF input, no remote daemon, no arbitrary names, no global prune.
Run only as a trusted host operator. Docker access is administrative authority.
"""
from datetime import datetime, timedelta, timezone
import re
import subprocess
import sys

from app import pdf_job_health

ENGINE = ["/usr/bin/docker", "--host", "unix:///var/run/docker.sock"]
ENV = {"PATH": "/usr/bin:/bin", "LANG": "C"}
LABEL = "org.tramitia.pdf-worker=disposable"
NAME = re.compile(r"tramitia-pdf-job-[0-9a-f]{32}")
IDENTITY = re.compile(r"[0-9a-f]{64}")
MAX_AGE = timedelta(seconds=60)
MAX_JOBS = 32


def _docker(*args):
    # Fixed local engine. Never expose Docker diagnostics or container env.
    result = subprocess.run(
        ENGINE + list(args), env=ENV, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        check=True, timeout=3, text=True,
    )
    return result.stdout.strip()


def _list_jobs():
    result = _docker("ps", "--all", "--no-trunc", "--filter", "label=" + LABEL,
                     "--format", "{{.ID}}|{{.Names}}")
    rows = result.splitlines()
    if len(rows) > MAX_JOBS:
        raise RuntimeError("Too many labeled jobs; operator intervention required")
    jobs = []
    for row in rows:
        identity, name = row.split("|", 1)
        if not IDENTITY.fullmatch(identity):
            raise RuntimeError("Invalid container identity")
        # A label alone is insufficient. Leave other containers untouched.
        if NAME.fullmatch(name):
            jobs.append((identity, name))
    return jobs


def _created_at(value):
    # Docker uses RFC3339 with nanoseconds. Python only needs microseconds.
    value = re.sub(r"(\.\d{6})\d+(?=Z|[+-]\d\d:\d\d$)", r"\1", value)
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Missing timezone")
    return parsed.astimezone(timezone.utc)


def reap_expired(*, now=None):
    """Delete only old, matching containers by immutable full ID.

    If a normal --rm races inspection, confirm absence or fail closed.
    A failed daemon call is not proof of cleanup.
    """
    now = datetime.now(timezone.utc) if now is None else now
    if now.tzinfo is None:
        raise ValueError("Timezone-aware clock required")
    removed = 0
    for identity, name in _list_jobs():
        try:
            details = _docker(
                "inspect", "--type", "container", "--format",
                '{{.Id}}|{{.Name}}|{{.Created}}|{{index .Config.Labels "org.tramitia.pdf-worker"}}',
                identity,
            )
        except subprocess.CalledProcessError:
            if identity not in {i for i, _ in _list_jobs()}:
                continue
            raise
        actual_id, actual_name, created, label = details.split("|", 3)
        if (actual_id != identity or actual_name != "/" + name
                or label != "disposable"):
            raise RuntimeError("Container identity or classification changed")
        age = now - _created_at(created)
        if age < MAX_AGE:
            continue
        try:
            _docker("rm", "--force", identity)
        except subprocess.CalledProcessError:
            # --rm can win the race. Verify absence below in either case.
            pass
        remaining = _docker("ps", "--all", "--no-trunc", "--filter",
                            "id=" + identity, "--format", "{{.ID}}")
        if remaining:
            raise RuntimeError("Could not confirm expired job removal")
        removed += 1
    return removed


def main():
    try:
        require_reaper = pdf_job_health.required()
        if require_reaper:
            pdf_job_health.invalidate()
        count = reap_expired()
        if require_reaper:
            pdf_job_health.publish()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print("<3>TRAMITIA_PDF_REAPER_FAILED",
              file=sys.stderr)
        return 2
    if count:
        print(f"<4>TRAMITIA_PDF_EXPIRED_JOBS_REMOVED count={count}")
    else:
        print("TRAMITIA_PDF_REAPER_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
