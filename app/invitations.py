"""Secure tenant-scoped invitations (token digest only; never store raw token)."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from psycopg2.extras import RealDictCursor

from app.db import get_conn
from app.auth import hash_password
from app import invitation_email
from app.staff import _actor_role, StaffForbidden, StaffConflict

INVITE_HOURS = 24


class InvalidInvitation(Exception):
    pass


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _lock_organization(cursor, organization_id: int) -> bool:
    # Serialize invitation issuance and consumption within this organization.
    # NO KEY UPDATE permits foreign-key checks but excludes another invitation
    # transaction or an administrative update of the organization row.
    cursor.execute(
        """SELECT id FROM organizations WHERE id = %s AND is_active
           FOR NO KEY UPDATE""",
        (organization_id,),
    )
    return cursor.fetchone() is not None


def create_invitation(organization_id: int, actor_id: int, email: str, role: str) -> str:
    if role not in ("employee", "admin"):
        raise StaffForbidden()
    verified = invitation_email.email_mode()
    token = ('v2.' if verified else '') + secrets.token_urlsafe(32)
    code = invitation_email.proof(_digest(token), organization_id, email) if verified else None
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            if not _lock_organization(cursor, organization_id):
                raise StaffForbidden()
            actor_role = _actor_role(cursor, organization_id, actor_id)
            if role == "admin" and actor_role != "owner":
                raise StaffForbidden()
            cursor.execute("SELECT 1 FROM users WHERE email = %s", (email,))
            if cursor.fetchone():
                # Explicit cross-organization onboarding requires a future consent flow.
                raise StaffConflict()
            # Supersede previous unaccepted invitations to the same address.
            cursor.execute(
                """
                UPDATE staff_invitations SET revoked_at = NOW()
                WHERE organization_id = %s AND email = %s
                  AND consumed_at IS NULL AND revoked_at IS NULL
                """,
                (organization_id, email),
            )
            cursor.execute(
                """
                INSERT INTO staff_invitations
                    (organization_id, email, role, invited_by, token_hash, expires_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (organization_id, email, role, actor_id, _digest(token),
                 datetime.now(timezone.utc) + timedelta(hours=INVITE_HOURS)),
            )
        conn.commit()
        # SMTP must not hold SQL locks. A failed delivery leaves an unused,
        # undisclosed token; reissue revokes it.
        if verified:
            invitation_email.send_proof(email, code)
        return token
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def accept_invitation(token: str, password: str, email_proof: str | None = None) -> None:
    # Do not process oversized or malformed attacker input.
    if not token or len(token) > 200:
        raise InvalidInvitation()
    mode = invitation_email.email_mode()
    verified = token.startswith('v2.')
    # The prefix is part of the hashed token. Removing it changes the digest.
    if (mode and not verified) or (verified and not email_proof):
        raise InvalidInvitation()
    conn = get_conn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            # First resolve scope without locking an invitation; acquire the
            # organization lock in the same order as issuance, then re-read.
            digest = _digest(token)
            cursor.execute(
                "SELECT organization_id FROM staff_invitations WHERE token_hash = %s",
                (digest,),
            )
            scope = cursor.fetchone()
            if not scope or not _lock_organization(cursor, scope["organization_id"]):
                raise InvalidInvitation()
            cursor.execute(
                """
                SELECT i.id, i.email, i.role, i.organization_id
                FROM staff_invitations i
                JOIN organizations o ON o.id = i.organization_id
                JOIN memberships inviter ON inviter.organization_id = i.organization_id
                    AND inviter.user_id = i.invited_by
                JOIN users u ON u.id = i.invited_by
                WHERE i.token_hash = %s AND i.organization_id = %s
                  AND i.consumed_at IS NULL AND i.revoked_at IS NULL
                  AND i.expires_at > clock_timestamp()
                  AND o.is_active AND u.is_active AND inviter.is_active
                  AND inviter.role IN ('owner','admin')
                  AND (i.role = 'employee' OR inviter.role = 'owner')
                FOR UPDATE OF i
                FOR SHARE OF inviter, u
                """,
                (digest, scope["organization_id"]),
            )
            invitation = cursor.fetchone()
            if not invitation:
                raise InvalidInvitation()
            if verified and not invitation_email.matches(
                email_proof, digest, invitation['organization_id'], invitation['email']
            ):
                raise InvalidInvitation()
            # A row lock may have waited beyond expiry. Recheck using wall
            # clock after locking, not the transaction's fixed NOW().
            cursor.execute(
                "SELECT expires_at > clock_timestamp() AS valid FROM staff_invitations WHERE id = %s",
                (invitation["id"],),
            )
            if not cursor.fetchone()["valid"]:
                raise InvalidInvitation()
            cursor.execute(
                """
                INSERT INTO users (email, password_hash)
                VALUES (%s, %s) ON CONFLICT (email) DO NOTHING RETURNING id
                """,
                (invitation["email"], hash_password(password)),
            )
            user = cursor.fetchone()
            if not user:
                raise InvalidInvitation()
            cursor.execute(
                """
                INSERT INTO memberships (user_id, organization_id, role)
                VALUES (%s, %s, %s)
                """,
                (user["id"], invitation["organization_id"], invitation["role"]),
            )
            cursor.execute(
                "UPDATE staff_invitations SET consumed_at = NOW() WHERE id = %s",
                (invitation["id"],),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
