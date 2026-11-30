"""Extract PDFs in a separate short-lived, resource-capped Python process.

The child is deliberately not given JWT / DB secrets. This is defense in depth,
not a true security sandbox; production needs OS/container separation.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import threading
import time
import uuid

_LOGGER = logging.getLogger(__name__)

MAX_WORKER_SECONDS = 15
MAX_WORKER_STDOUT_BYTES = 3_000_000
_CONTAINER_PREFIX = "tramitia-pdf-job-"
_CONTAINER_LABEL = "org.tramitia.pdf-worker=disposable"
_WORKER = Path(__file__).with_name("pdf_worker.py")
# Prevent simultaneous PDF jobs from multiplying the memory budget.
# This is per web-server process, not a fleet-wide queue.
_WORKER_SLOT = threading.BoundedSemaphore(1)


class PdfProcessingError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


_MESSAGES = {
    "encrypted": (400, "El PDF está protegido. Sube una copia sin contraseña."),
    "empty": (400, "El PDF no contiene páginas."),
    "page_limit": (413, "El PDF supera el límite de {pages} páginas."),
    "text_limit": (413, "El PDF supera el límite de {chars:,} caracteres de texto."),
    "invalid": (400, "No se puede leer el PDF. Comprueba que sea válido y no esté dañado."),
}


def _minimal_environment() -> dict[str, str]:
    # The PDF parser cannot read credentials from the server's environment.
    allow = ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "TMP", "TEMP")
    return {key: os.environ[key] for key in allow if key in os.environ}


def _worker_launch(max_pages: int, max_chars: int) -> tuple[list[str], dict[str, str]]:
    """Select either the local test worker or a disposable container.

    Container mode is opt-in, requires a pre-built local image and a trusted
    Docker daemon. Never mount the web app filesystem or inherit its secrets.
    """
    backend = os.environ.get("TRAMITIA_PDF_WORKER_BACKEND", "subprocess")
    if backend == "subprocess":
        return (
            [sys.executable, "-I", str(_WORKER), str(max_pages), str(max_chars)],
            _minimal_environment(),
        )
    if backend != "container":
        raise PdfProcessingError(503, "Configuración del analizador PDF no válida.")

    image = os.environ.get("TRAMITIA_PDF_WORKER_IMAGE", "tramitia-pdf-worker:local")
    if not re.fullmatch(r"[a-z0-9][a-z0-9._:/-]{0,150}", image):
        raise PdfProcessingError(503, "La imagen del analizador PDF no es válida.")

    # Explicitly bind to the LOCAL engine. Do not honor the web process's
    # DOCKER_HOST/DOCKER_CONTEXT (which could transmit client PDFs remotely).
    docker_host = ("npipe:////./pipe/docker_engine" if sys.platform == "win32"
                   else "unix:///var/run/docker.sock")
    command = [
        "docker", "--host", docker_host, "run", "--rm", "--interactive",
        "--name", _CONTAINER_PREFIX + uuid.uuid4().hex,
        "--label", _CONTAINER_LABEL,
        "--pull=never",
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=32",
        "--memory=768m", "--memory-swap=768m", "--cpus=1",
        "--user=65534:65534",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=8m",
        "--log-driver=none",
        "--env", "PYTHONDONTWRITEBYTECODE=1",
        image, str(max_pages), str(max_chars),
    ]
    # Keep Docker CLI startup environment minimal; no application credentials.
    return command, _minimal_environment()


_BROKER_ERRORS = {
    "invalid": (400, "El documento PDF no es válido o está protegido."),
    "too_large": (413, "El PDF supera el límite de páginas o de texto."),
    "failed": (422, "El analizador de PDF no pudo completar la operación."),
    "unavailable": (503, "El servicio de análisis de PDF no está disponible."),
    "busy": (503, "El servicio de análisis de PDF está ocupado. Inténtalo de nuevo."),
}


def _remaining_socket_timeout(connection: socket.socket, deadline: float) -> None:
    """Bound a whole socket exchange, even when a peer drip-feeds each recv.

    Socket timeouts alone cap each individual operation, NOT total duration.
    Use one monotonic deadline shared by connect, send and all response reads.
    """
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("PDF socket exchange exceeded its total deadline")
    connection.settimeout(remaining)


def _read_broker_exact(
    connection: socket.socket, length: int, *, deadline: float
) -> bytes:
    data = bytearray()
    while len(data) < length:
        _remaining_socket_timeout(connection, deadline)
        chunk = connection.recv(min(65536, length - len(data)))
        if not chunk:
            raise ConnectionError("Broker connection was closed")
        data.extend(chunk)
    return bytes(data)


def _request_fixed_socket(
    data: bytes, max_pages: int, max_chars: int, *, target: str,
    expected_peer_uid: int | None = None,
) -> bytes:
    """Fixed binary protocol, optionally binding trust to the kernel peer UID.

    Isolated Web-to-broker and broker-to-parser links MUST authenticate the
    other service before transmitting untrusted PDF bytes. Linux SO_PEERCRED
    supplies the actual socket peer UID, never an untrusted payload field.
    """
    if not hasattr(socket, "AF_UNIX") or not Path(target).is_absolute():
        raise PdfProcessingError(503, "Ruta o servicio PDF aislado no válido.")
    deadline = time.monotonic() + MAX_WORKER_SECONDS + 5
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            _remaining_socket_timeout(connection, deadline)
            connection.connect(target)
            if expected_peer_uid is not None:
                if sys.platform != "linux" or not hasattr(socket, "SO_PEERCRED"):
                    raise PdfProcessingError(
                        503, "No se puede verificar la identidad del parser."
                    )
                credentials = connection.getsockopt(
                    socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
                )
                _pid, uid, _gid = struct.unpack("3i", credentials)
                if uid != expected_peer_uid:
                    raise PdfProcessingError(
                        503, "El servicio de análisis no tiene la identidad esperada."
                    )
            _remaining_socket_timeout(connection, deadline)
            connection.sendall(struct.pack("!III", len(data), max_pages, max_chars) + data)
            size = struct.unpack(
                "!I", _read_broker_exact(connection, 4, deadline=deadline)
            )[0]
            if size > MAX_WORKER_STDOUT_BYTES or size == 0:
                raise ValueError("Oversized socket output")
            return _read_broker_exact(connection, size, deadline=deadline)
    except (OSError, ConnectionError, TimeoutError) as exc:
        raise PdfProcessingError(
            503, "No se pudo contactar con el servicio aislado de PDF."
        ) from exc
    except (ValueError, struct.error) as exc:
        raise PdfProcessingError(422, "Respuesta del servicio PDF no válida.") from exc


def _broker_request(data: bytes, max_pages: int, max_chars: int) -> bytes:
    """Web -> broker. Isolated mode authenticates the kernel peer UID.

    The expected UID comes from a socket in a protected, broker-owned
    directory; it is also checked at connection time using SO_PEERCRED.
    A replaced socket owned by another account cannot receive PDF bytes.
    """
    target = os.getenv("TRAMITIA_BROKER_SOCKET", "/run/tramitia/pdf-broker.sock")
    expected_uid = None
    if os.getenv("TRAMITIA_DEPLOYMENT_PROFILE", "development") == "isolated":
        if sys.platform != "linux" or not hasattr(socket, "SO_PEERCRED"):
            raise PdfProcessingError(503, "No se puede verificar la identidad del broker.")
        path = Path(target)
        try:
            if not path.is_absolute() or path.is_symlink():
                raise PdfProcessingError(503, "Socket del broker no válido.")
            details = path.stat()
        except OSError as exc:
            raise PdfProcessingError(503, "Socket del broker no disponible.") from exc
        if (not stat.S_ISSOCK(details.st_mode)
                or details.st_uid in (0, os.geteuid())):
            raise PdfProcessingError(503, "Identidad del broker no válida.")
        expected_uid = details.st_uid
    return _request_fixed_socket(
        data, max_pages, max_chars, target=target, expected_peer_uid=expected_uid
    )


def _parser_socket_request(data: bytes, max_pages: int, max_chars: int) -> bytes:
    """Broker -> separately containerized parser: verify Linux peer UID."""
    target = os.getenv("TRAMITIA_PARSER_SOCKET", "")
    raw = os.getenv("TRAMITIA_PARSER_ALLOWED_PEER_UID", "")
    if not raw.isascii() or not raw.isdecimal() or not target:
        raise PdfProcessingError(503, "Identidad o socket del parser sin configurar.")
    uid = int(raw)
    if uid <= 0 or uid >= (1 << 32) or uid == os.geteuid():
        raise PdfProcessingError(503, "Identidad del parser no válida.")
    return _request_fixed_socket(
        data, max_pages, max_chars, target=target, expected_peer_uid=uid
    )


def _run_bounded_worker(
    command: list[str], data: bytes, environment: dict[str, str],
) -> subprocess.CompletedProcess:
    """Read at most MAX_WORKER_STDOUT_BYTES + 1 bytes, even for a hostile child.

    A feeder and a bounded reader run concurrently so a child that writes
    stdout before consuming stdin cannot deadlock the caller. The deadline
    covers writing stdin, reading stdout and process exit, not merely CPU.
    """
    try:
        child = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
            start_new_session=(os.name == "posix"),
        )
    except OSError as exc:
        raise PdfProcessingError(
            503, "El servicio de análisis de PDF no está disponible."
        ) from exc

    deadline = time.monotonic() + MAX_WORKER_SECONDS
    chunks: list[bytes] = []
    read_errors: list[Exception] = []
    write_errors: list[Exception] = []

    def _feed() -> None:
        try:
            child.stdin.write(data)
            child.stdin.flush()
        except (OSError, ValueError) as exc:
            write_errors.append(exc)
        finally:
            try:
                child.stdin.close()
            except OSError:
                pass

    def _read_capped() -> None:
        try:
            # Buffered read(n) returns at most n bytes or earlier at EOF.
            # Stop as soon as the child crosses the permitted output size.
            chunks.append(child.stdout.read(MAX_WORKER_STDOUT_BYTES + 1))
        except (OSError, ValueError) as exc:
            read_errors.append(exc)

    feeder = threading.Thread(target=_feed, daemon=True)
    reader = threading.Thread(target=_read_capped, daemon=True)
    try:
        feeder.start()
        reader.start()
        reader.join(timeout=max(0, deadline - time.monotonic()))
        if reader.is_alive():
            raise PdfProcessingError(
                422, "El análisis del PDF superó el tiempo máximo permitido."
            )
        if read_errors or not chunks:
            raise PdfProcessingError(
                422, "No se pudo leer la respuesta del analizador PDF."
            )
        if len(chunks[0]) > MAX_WORKER_STDOUT_BYTES:
            raise PdfProcessingError(
                422, "El analizador PDF superó el límite de salida permitido."
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(command, MAX_WORKER_SECONDS)
        code = child.wait(timeout=remaining)
        feeder.join(timeout=max(0, deadline - time.monotonic()))
        if feeder.is_alive():
            raise subprocess.TimeoutExpired(command, MAX_WORKER_SECONDS)
        if write_errors:
            raise PdfProcessingError(
                422, "No se pudo transmitir el PDF al analizador."
            )
        return subprocess.CompletedProcess(command, code, stdout=chunks[0])
    except subprocess.TimeoutExpired as exc:
        raise PdfProcessingError(
            422, "El análisis del PDF superó el tiempo máximo permitido."
        ) from exc
    finally:
        # Kill the private process group even if its original leader has
        # already exited: a hostile descendant can inherit stdout, leave
        # read() blocked and otherwise survive the parent process. This is
        # also safe on successful jobs: the PDF worker does not need children.
        # The group was created by start_new_session=True in Popen.
        if os.name == "posix":
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass  # No leader or surviving descendants remain.
            except OSError:
                if child.poll() is None:
                    child.kill()
        elif child.poll() is None:
            child.kill()

        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)
        feeder.join(timeout=1)
        reader.join(timeout=1)
        child.stdout.close()
        if child.stdin and not feeder.is_alive() and not child.stdin.closed:
            child.stdin.close()


def _run_disposable_container(
    command: list[str], data: bytes, environment: dict[str, str],
) -> subprocess.CompletedProcess:
    """Run a single-document Docker worker and verify cleanup via local engine.

    Killing the Docker CLI alone does not prove that the daemon stopped the
    container. Remove and verify this job's unique name, never prune unrelated
    containers. A daemon outage or uncertain cleanup is a controlled 503.
    This is not a guarantee against broker/host crashes: an independent
    host-side lifecycle supervisor remains a deployment requirement.
    """
    try:
        index = command.index("--name")
        name = command[index + 1]
    except (ValueError, IndexError) as exc:
        raise PdfProcessingError(503, "Configuración del contenedor PDF no válida.") from exc
    if (command[:3] != ["docker", "--host",
                        ("npipe:////./pipe/docker_engine" if sys.platform == "win32"
                         else "unix:///var/run/docker.sock")]
            or command[3:4] != ["run"]
            or not re.fullmatch(_CONTAINER_PREFIX + r"[0-9a-f]{32}", name)
            or "--rm" not in command):
        raise PdfProcessingError(503, "Configuración del contenedor PDF no válida.")
    engine = command[:3]
    from app import pdf_job_health
    phase = "supervisor_health"
    try:
        require_reaper = pdf_job_health.required()
        if require_reaper:
            pdf_job_health.verify()
            # Single trusted broker, one active slot. Refuse even a young
            # orphan or unexpected labeled container; never launch another.
            phase = "daemon_check"
            existing = subprocess.run(
                engine + ["ps", "--all", "--filter", "label=" + _CONTAINER_LABEL,
                          "--format", "{{.ID}}"],
                env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=2, check=True,
            )
            if existing.stdout.strip():
                phase = "prior_job"
                raise RuntimeError("Prior disposable PDF job still exists")
            phase = "supervisor_health"
            pdf_job_health.verify()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        # Only fixed vocabulary; never log exception text, paths or PDF data.
        _LOGGER.warning("TRAMITIA_PDF_ADMISSION_DENIED reason=%s", phase)
        raise PdfProcessingError(
            503, "El supervisor de PDF no está disponible o quedan trabajos pendientes."
        ) from exc
    try:
        return _run_bounded_worker(command, data, environment)
    finally:
        try:
            # --rm usually handles normal exits. Force removal is necessary
            # after a cancelled/hung CLI, and can report nonzero if --rm won.
            subprocess.run(
                engine + ["rm", "--force", name],
                env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=3, check=False,
            )
            remaining = subprocess.run(
                engine + ["ps", "--all", "--filter", "name=^/" + name + "$",
                          "--format", "{{.Names}}"],
                env=environment, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=2, check=True,
            )
            if remaining.stdout.strip():
                raise RuntimeError("Disposable PDF container still exists")
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            _LOGGER.error("TRAMITIA_PDF_CLEANUP_UNCONFIRMED")
            if require_reaper:
                try:
                    pdf_job_health.invalidate()
                except (OSError, RuntimeError):
                    # No success is returned. Admission also checks the daemon.
                    pass
            raise PdfProcessingError(
                503, "No se pudo confirmar la eliminación del contenedor PDF."
            ) from exc


def _parse_pdf_document_unlocked(
    data: bytes,
    *,
    max_pages: int = 50,
    max_chars: int = 200_000,
) -> tuple[str, int]:
    if not (1 <= max_pages <= 50 and 1 <= max_chars <= 200_000):
        raise ValueError("Invalid worker resource limits")

    backend = os.getenv("TRAMITIA_PDF_WORKER_BACKEND", "subprocess")
    if backend == "broker":
        response = _broker_request(data, max_pages, max_chars)
    elif backend == "parser_socket":
        response = _parser_socket_request(data, max_pages, max_chars)
    else:
        command, environment = _worker_launch(max_pages, max_chars)
        runner = _run_disposable_container if backend == "container" else _run_bounded_worker
        completed = runner(command, data, environment)

        if completed.returncode != 0 or len(completed.stdout) > MAX_WORKER_STDOUT_BYTES:
            raise PdfProcessingError(
                422, "No se pudo procesar el PDF dentro de los límites de seguridad."
            )
        response = completed.stdout
    try:
        result = json.loads(response)
        if not isinstance(result, dict):
            raise ValueError("bad worker response")
        if "broker_error" in result:
            code = result["broker_error"]
            if code not in _BROKER_ERRORS:
                raise ValueError("bad broker error")
            status, message = _BROKER_ERRORS[code]
            raise PdfProcessingError(status, message)
        if "error" in result:
            code = result["error"]
            if code not in _MESSAGES:
                raise ValueError("bad worker error")
            status, template = _MESSAGES[code]
            raise PdfProcessingError(
                status, template.format(pages=max_pages, chars=max_chars)
            )
        text = result["text"]
        pages = result["pages"]
        if not isinstance(text, str) or not isinstance(pages, int):
            raise ValueError("bad worker result")
        if pages < 1 or pages > max_pages or len(text) > max_chars:
            raise ValueError("worker exceeded limits")
        return text, pages
    except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
        raise PdfProcessingError(
            422, "El analizador devolvió una respuesta no válida."
        ) from exc


def parse_pdf_document(
    data: bytes,
    *,
    max_pages: int = 50,
    max_chars: int = 200_000,
) -> tuple[str, int]:
    """At most one PDF subprocess per web-server process; fail fast on overload."""
    if not _WORKER_SLOT.acquire(blocking=False):
        raise PdfProcessingError(
            503, "El analizador está ocupado. Vuelve a intentarlo en unos momentos."
        )
    try:
        return _parse_pdf_document_unlocked(
            data, max_pages=max_pages, max_chars=max_chars
        )
    finally:
        _WORKER_SLOT.release()
