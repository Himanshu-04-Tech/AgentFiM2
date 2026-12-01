"""
Email Provider Protocol, OutboxProvider, SmtpProvider, and Safe Email Builder (Day 11).

- Plain text only (no HTML, no attachments, no tracking pixels).
- Headers set strictly via email.message.EmailMessage API (CR/LF rejected).
- Links in LLM-drafted bodies stripped unless host is in EMAIL_ALLOWED_LINK_DOMAINS.
- Fixed compliance footer appended by the backend.
"""

from dataclasses import dataclass
from email.message import EmailMessage as StdEmailMessage
import re
import smtplib
import socket
import ssl
from typing import List, Optional, Protocol
from urllib.parse import urlparse

from backend.core.config import settings
from backend.services.proposal_validation import strip_body_control_chars

_URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.IGNORECASE)


@dataclass(frozen=True)
class PreparedEmail:
    to_email: str
    subject: str
    body: str
    from_email: str
    reply_to: Optional[str] = None
    cc: Optional[List[str]] = None
    business_name: str = ""


@dataclass(frozen=True)
class SendResult:
    status: str  # "sent" | "failed" | "suppressed" | "unknown"
    provider_message_id: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    mode_label: str = "recorded_not_sent"


class EmailProvider(Protocol):
    def send(self, message: PreparedEmail) -> SendResult:
        ...


def sanitize_email_body(
    raw_body: str,
    *,
    business_name: str,
    allowed_link_domains: Optional[List[str]] = None,
) -> str:
    """
    Strip control chars, replace disallowed URLs with '[link removed]',
    truncate to 5000 chars, and append fixed backend footer.
    """
    cleaned = strip_body_control_chars(raw_body or "").strip()
    allowed = {d.strip().lower() for d in (allowed_link_domains or []) if d and d.strip()}

    def _replace_url(match: re.Match) -> str:
        url = match.group(0)
        try:
            host = (urlparse(url).hostname or "").lower()
        except Exception:
            host = ""
        if host and any(host == dom or host.endswith(f".{dom}") for dom in allowed):
            return url
        return "[link removed]"

    cleaned = _URL_RE.sub(_replace_url, cleaned)
    footer = f"\n\n---\nSent on behalf of {business_name or 'your business'} via AgentFi"
    max_body = 5000 - len(footer)
    if len(cleaned) > max_body:
        cleaned = cleaned[:max_body].rstrip()
    return f"{cleaned}{footer}"


def _assert_no_crlf(value: str, field_name: str) -> str:
    if "\r" in value or "\n" in value:
        raise ValueError(f"{field_name} must not contain CR or LF characters")
    return value


def build_mime_email(msg: PreparedEmail) -> StdEmailMessage:
    """Construct a plain-text-only stdlib EmailMessage using safe header APIs."""
    to_addr = _assert_no_crlf(msg.to_email.strip(), "to_email")
    from_addr = _assert_no_crlf(msg.from_email.strip(), "from_email")
    subj = _assert_no_crlf(msg.subject.strip(), "subject")[:200]

    mime = StdEmailMessage()
    mime["From"] = from_addr
    mime["To"] = to_addr
    mime["Subject"] = subj
    if msg.reply_to:
        mime["Reply-To"] = _assert_no_crlf(msg.reply_to.strip(), "reply_to")
    if msg.cc:
        clean_cc = [_assert_no_crlf(c.strip(), "cc") for c in msg.cc if c and c.strip()]
        if clean_cc:
            mime["Cc"] = ", ".join(clean_cc[:2])

    mime.set_content(msg.body, subtype="plain", charset="utf-8")
    return mime


class OutboxProvider:
    """Default safe provider: performs zero network/SMTP calls."""

    def send(self, message: PreparedEmail) -> SendResult:
        _ = build_mime_email(message)
        return SendResult(
            status="sent",
            provider_message_id=None,
            error_code=None,
            error_message=None,
            mode_label="recorded_not_sent",
        )


class SmtpProvider:
    """Stdlib smtplib STARTTLS provider with strict timeouts and delivery classification."""

    def send(self, message: PreparedEmail) -> SendResult:
        mime = build_mime_email(message)
        host = settings.EMAIL_SMTP_HOST
        port = int(settings.EMAIL_SMTP_PORT)
        timeout = max(1, int(settings.EMAIL_SMTP_TIMEOUT_SECONDS))
        ctx = ssl.create_default_context()

        try:
            with smtplib.SMTP(host, port, timeout=timeout) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                if settings.EMAIL_SMTP_USERNAME and settings.EMAIL_SMTP_PASSWORD:
                    server.login(settings.EMAIL_SMTP_USERNAME, settings.EMAIL_SMTP_PASSWORD)
                try:
                    refused = server.send_message(mime)
                except (socket.timeout, TimeoutError, smtplib.SMTPServerDisconnected):
                    return SendResult(
                        status="unknown",
                        error_code="DELIVERY_UNKNOWN",
                        error_message="SMTP connection timed out or dropped during message transmission",
                        mode_label="email_sent_smtp",
                    )
                if refused:
                    return SendResult(
                        status="failed",
                        error_code="SMTP_REJECTED",
                        error_message="Recipient rejected by SMTP server",
                        mode_label="email_sent_smtp",
                    )
                msg_id = str(mime.get("Message-ID") or "").strip() or None
                return SendResult(
                    status="sent",
                    provider_message_id=msg_id,
                    mode_label="email_sent_smtp",
                )
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
            return SendResult(
                status="failed",
                error_code="SMTP_REJECTED",
                error_message="SMTP server rejected the message",
                mode_label="email_sent_smtp",
            )
        except (smtplib.SMTPAuthenticationError, smtplib.SMTPConnectError, OSError):
            return SendResult(
                status="failed",
                error_code="SMTP_UNAVAILABLE",
                error_message="SMTP server unavailable or authentication failed",
                mode_label="email_sent_smtp",
            )
