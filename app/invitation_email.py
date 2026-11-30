"""Opt-in independent email proof. No provider is configured by default."""
import hashlib
import hmac
import json
import os
import re
import smtplib
import ssl
from email.message import EmailMessage


class InvitationDeliveryUnavailable(Exception):
    pass


def email_mode():
    mode = os.getenv("TRAMITIA_INVITATION_MODE", "legacy")
    if mode not in ("legacy", "email"):
        raise InvitationDeliveryUnavailable()
    return mode == "email"


def proof(token_digest, organization_id, email):
    key = os.getenv("TRAMITIA_INVITATION_PROOF_KEY", "")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", key):
        raise InvitationDeliveryUnavailable()
    message = json.dumps([token_digest, organization_id, email],
                         separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return hmac.new(bytes.fromhex(key), b"tramitia-invite-email-v1\0" + message,
                    hashlib.sha256).hexdigest()


def matches(supplied, token_digest, organization_id, email):
    expected = proof(token_digest, organization_id, email)
    return (isinstance(supplied, str)
            and re.fullmatch(r"[0-9a-f]{64}", supplied) is not None
            and hmac.compare_digest(supplied, expected))


def send_proof(email, code):
    host = os.getenv("TRAMITIA_SMTP_HOST", "")
    username = os.getenv("TRAMITIA_SMTP_USER", "")
    password = os.getenv("TRAMITIA_SMTP_PASSWORD", "")
    sender = os.getenv("TRAMITIA_SMTP_FROM", "")
    if not host or not username or not password or not sender:
        raise InvitationDeliveryUnavailable()
    try:
        # Deliberately limited mailbox syntax; no address lists.
        for address in (email, sender):
            if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}", address):
                raise ValueError("Invalid mailbox")
        message = EmailMessage()
        message["From"] = sender
        message["To"] = email
        message["Subject"] = "TramitIA — verificación de invitación"
        message.set_content("Código de verificación:\n\n" + code
                            + "\n\nÚsalo solo en TramitIA con tu enlace privado."
                            + "\nSi no esperabas esta invitación, ignora el mensaje.")
        with smtplib.SMTP_SSL(host, 465, timeout=8,
                              context=ssl.create_default_context()) as client:
            client.login(username, password)
            if client.send_message(message, from_addr=sender, to_addrs=[email]):
                raise InvitationDeliveryUnavailable()
    except (OSError, ValueError, smtplib.SMTPException):
        raise InvitationDeliveryUnavailable() from None
