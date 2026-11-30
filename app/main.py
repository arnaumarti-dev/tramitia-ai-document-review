import hashlib
import re
from contextlib import asynccontextmanager
from typing import Optional, Literal

from fastapi import FastAPI, UploadFile, File, HTTPException, Query, Depends, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from pathlib import Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse, FileResponse, Response
from pydantic import BaseModel, Field

from app.auth import Principal, authenticate, current_principal, issue_token, TOKEN_MINUTES
from app.staff import (StaffForbidden, StaffConflict, StaffNotFound,
                       list_staff as staff_list, disable_staff as staff_disable)
from app.invitations import create_invitation, accept_invitation, InvalidInvitation
from app.invitation_email import InvitationDeliveryUnavailable
from app.passwords import change_password, InvalidPassword
from app.pdf_processing import parse_pdf_document, PdfProcessingError
from app.analysis_rate_limit import (
    consume_analysis_quota, AnalysisQuotaExceeded, AnalysisQuotaUnavailable,
)
from app.peer_rate_limit import (
    enforce_peer_rate_limit, resolve_request_peer, PeerRateLimited, PeerRateLimitUnavailable,
)
from app.upload_body_limit import UploadBodyLimit
from app.deployment_guard import validate_web_deployment

from app.schemas.report import Report
from app.core.validators import validate_subsidy_application
from app.repository import (
    save_analysis,
    list_analyses,
    get_analysis_by_id,
    get_analysis_export,
    delete_analysis,
    list_deletion_events,
    list_access_events,
)

@asynccontextmanager
async def isolated_startup_lifespan(_app: FastAPI):
    # Modern FastAPI startup hook; fail closed before accepting web requests.
    validate_web_deployment()
    yield


app = FastAPI(title="TramitIA MVP", lifespan=isolated_startup_lifespan)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_DIR = PROJECT_ROOT / "frontend"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 50
MAX_EXTRACTED_TEXT_CHARS = 200_000

app.mount("/frontend", StaticFiles(directory=FRONTEND_DIR), name="frontend")


@app.get("/", include_in_schema=False)
def serve_frontend():
    return FileResponse(FRONTEND_DIR / "index.html")

# CORS para frontend local (python http.server, live server, etc.)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8080",
        "http://localhost:8080",
        "http://127.0.0.1:5500",
        "http://localhost:5500",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"status": "ok"}


def _consume_peer_budget(request: Request, category: str) -> None:
    # Only trust an X-Real-IP supplied by a strictly allowlisted direct
    # proxy; other forwarded headers are always ignored.
    try:
        peer = resolve_request_peer(request)
        enforce_peer_rate_limit(peer, category)
    except PeerRateLimited as exc:
        raise HTTPException(
            status_code=429,
            detail="Demasiadas solicitudes desde esta conexión. Inténtalo más tarde.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except PeerRateLimitUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="El control de acceso por conexión no está disponible.",
        ) from exc


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)
    organization: str = Field(min_length=1, max_length=80)


@app.post("/auth/login")
def login(request: LoginRequest, client_request: Request):
    _consume_peer_budget(client_request, "login")
    principal = authenticate(request.email, request.password, request.organization)
    return {
        "access_token": issue_token(principal),
        "token_type": "bearer",
        "expires_in": TOKEN_MINUTES * 60,
        "role": principal.role,
        "user_id": principal.user_id,
    }


@app.get("/auth/me")
def whoami(principal: Principal = Depends(current_principal)):
    return {"user_id": principal.user_id, "organization_id": principal.organization_id,
            "role": principal.role}


def require_staff_manager(principal: Principal = Depends(current_principal)) -> Principal:
    if principal.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="No tienes permisos de administración.")
    return principal


class InviteStaffRequest(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    role: Literal["employee", "admin"] = "employee"


class AcceptInvitationRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    password: str = Field(min_length=12, max_length=128)
    email_proof: str | None = Field(default=None, max_length=64)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=12, max_length=128)


@app.post("/auth/invitations/accept")
def accept_staff_invitation(request: AcceptInvitationRequest, client_request: Request):
    _consume_peer_budget(client_request, "invitation")
    try:
        if request.email_proof is None:
            accept_invitation(request.token, request.password)
        else:
            accept_invitation(request.token, request.password, request.email_proof)
    except InvitationDeliveryUnavailable:
        raise HTTPException(status_code=503, detail="Verificación de invitaciones no disponible.") from None
    except InvalidInvitation as exc:
        raise HTTPException(
            status_code=400, detail="Invitación inválida, caducada o ya utilizada."
        ) from exc
    return {"status": "accepted"}


@app.post("/auth/password")
def update_own_password(request: ChangePasswordRequest,
                        principal: Principal = Depends(current_principal)):
    try:
        change_password(principal.user_id, principal.organization_id,
                        principal.session_version, request.current_password,
                        request.new_password)
    except InvalidPassword as exc:
        raise HTTPException(
            status_code=400, detail="Contraseña actual incorrecta o no se puede reutilizar."
        ) from exc
    return {"status": "updated", "reauthentication_required": True}


def _staff_error(exc: Exception) -> HTTPException:
    if isinstance(exc, StaffForbidden):
        return HTTPException(status_code=403, detail="No tienes permisos para esta operación.")
    if isinstance(exc, StaffNotFound):
        return HTTPException(status_code=404, detail="Empleado no encontrado.")
    return HTTPException(status_code=409, detail="No se puede crear la cuenta indicada.")


@app.get("/staff")
def get_staff(principal: Principal = Depends(require_staff_manager)):
    try:
        return {"items": staff_list(principal.organization_id, principal.user_id)}
    except StaffForbidden as exc:
        raise _staff_error(exc) from exc


@app.post("/staff/invitations", status_code=201)
def invite_staff_member(request: InviteStaffRequest,
                        principal: Principal = Depends(require_staff_manager)):
    email = request.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=422, detail="Correo electrónico no válido.")
    if request.role == "admin" and principal.role != "owner":
        raise HTTPException(status_code=403, detail="Solo el propietario puede invitar administradores.")
    try:
        token = create_invitation(principal.organization_id, principal.user_id,
                                  email, request.role)
    except (StaffForbidden, StaffConflict) as exc:
        raise _staff_error(exc) from exc
    except InvitationDeliveryUnavailable:
        raise HTTPException(status_code=503, detail="No se pudo entregar la verificación. Reemite la invitación.") from None
    # The proof is never returned to the manager.
    return {"invite_token": token, "expires_in": 24 * 60 * 60,
            "email_verification_required": token.startswith("v2.")}


@app.post("/staff/{user_id}/disable")
def disable_staff_member(user_id: int,
                         principal: Principal = Depends(require_staff_manager)):
    if user_id <= 0:
        raise HTTPException(status_code=404, detail="Empleado no encontrado.")
    try:
        staff_disable(principal.organization_id, principal.user_id, user_id)
    except (StaffForbidden, StaffNotFound) as exc:
        raise _staff_error(exc) from exc
    return {"status": "disabled"}


@app.post("/analyze", response_model=Report)
def analyze(request: Request, file: UploadFile = File(...), principal: Principal = Depends(current_principal)):
    # FastAPI runs the blocking subprocess call outside the event loop.
    data = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="El PDF supera el límite de 20 MB.")
    if not data:
        raise HTTPException(status_code=400, detail="El archivo está vacío.")

    # Check the file signature rather than trusting the submitted MIME type.
    # Reject non-PDF payloads before invoking the third-party parser.
    if not data.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail="El archivo no tiene una cabecera PDF válida.",
        )

    # This field is displayed in the UI, not interpreted as a filesystem path.
    # Avoid storing a client-supplied pathname or an excessively long filename.
    safe_filename = (file.filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not safe_filename or len(safe_filename) > 200:
        raise HTTPException(
            status_code=400,
            detail="El nombre del archivo PDF no es válido.",
        )

    # IP-aware admission precedes the tenant/user budget and PDF parser.
    _consume_peer_budget(request, "analyze")

    # Charge the authenticated user and organization *before* parsing. Two
    # counters are incremented atomically in PostgreSQL across API instances.
    # Rejected and invalid requests do not save a report.
    try:
        consume_analysis_quota(principal.user_id, principal.organization_id)
    except AnalysisQuotaExceeded as exc:
        raise HTTPException(
            status_code=429,
            detail=f"Has superado el límite de análisis por {exc.scope}.",
            headers={"Retry-After": str(exc.retry_after)},
        ) from exc
    except AnalysisQuotaUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail="El servicio de control de solicitudes no está disponible.",
        ) from exc

    # The untrusted document is parsed in a separate short-lived process,
    # with Linux CPU/address-space caps and a cross-platform wall timeout.
    try:
        text, page_count = parse_pdf_document(
            data, max_pages=MAX_PDF_PAGES,
            max_chars=MAX_EXTRACTED_TEXT_CHARS,
        )
    except PdfProcessingError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail=exc.message,
        ) from exc

    # hash del texto extraído (auditoría)
    text_sha256 = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()

    findings, score, status, summary = validate_subsidy_application(text)

    report = {
        "filename": safe_filename,
        "pages": page_count,
        "chars": len(text),
        "document_type": "subsidy_application",
        "score": score,
        "status": status,
        "summary": summary,
        "findings": [f.model_dump() for f in findings],
        "extracted_text": text,         # (si quieres, luego lo podemos recortar)
        "text_sha256": text_sha256,
    }

    new_id = save_analysis(report, principal.organization_id)

    # Response al cliente (no hace falta mandar extracted_text entero)
    report_out = dict(report)
    report_out.pop("extracted_text", None)
    report_out["id"] = new_id

    return report_out


@app.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: int, principal: Principal = Depends(current_principal)):
    row = get_analysis_by_id(analysis_id, principal.organization_id, principal.user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Analysis not found")
    return row


@app.delete("/analyses/{analysis_id}", status_code=204)
def remove_analysis(
    analysis_id: int, principal: Principal = Depends(require_staff_manager)
):
    # Only a current owner/admin may delete a report, scoped to their own
    # organization. Unknown and cross-tenant IDs return the same 404.
    if not delete_analysis(analysis_id, principal.organization_id, principal.user_id):
        raise HTTPException(status_code=404, detail="Analysis not found")
    return Response(status_code=204)


@app.get("/audit/deletions")
def deletion_audit(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_staff_manager),
):
    return list_deletion_events(principal.organization_id, limit=limit, offset=offset)


@app.get("/audit/accesses")
def access_audit(
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require_staff_manager),
):
    # Client cannot select organization, actor or arbitrary event types.
    return list_access_events(principal.organization_id, limit=limit, offset=offset)


@app.get("/analyses/{analysis_id}/export")
def export_analysis(analysis_id: int, principal: Principal = Depends(current_principal)):
    row = get_analysis_export(analysis_id, principal.organization_id, principal.user_id)
    if not row:
        raise HTTPException(status_code=404, detail="Analysis not found")

    return JSONResponse(
        content=jsonable_encoder(row),
        headers={
            "Content-Disposition": f'attachment; filename="analysis_{analysis_id}.json"'
        },
    )


@app.get("/analyses")
def get_analyses(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),

    filename: Optional[str] = Query(None, description="Filtra por nombre de archivo (contiene)"),
    min_score: Optional[int] = Query(None, ge=0, le=100, description="Score mínimo (0-100)"),
    status: Optional[str] = Query(None, description="OK / REVISAR / RIESGO"),
    document_type: Optional[str] = Query(None, description="Ej: subsidy_application"),
    principal: Principal = Depends(current_principal),
):
    return list_analyses(
        organization_id=principal.organization_id,
        limit=limit,
        offset=offset,
        filename=filename,
        min_score=min_score,
        status=status,
        document_type=document_type,
    )


# Keep the request-size guard OUTSIDE FastAPI's multipart parser and error
# middleware so an oversized streaming upload gets HTTP 413, not HTTP 500.
app = UploadBodyLimit(app)
