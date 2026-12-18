from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
import asyncio
import html as html_lib
import ipaddress
import logging
import os
import re
import smtplib
import socket
import ssl

from dotenv import load_dotenv

from database.db import get_db
from utils.crypto import decrypt_password
from utils.html_sanitizer import sanitize_email_html
from utils.html_templates import is_html

# Load environment variables
load_dotenv("secrets.env")
EMAIL_SENDER = os.getenv("EMAIL_SENDER")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_TIMEOUT = int(os.getenv("SMTP_TIMEOUT", "30"))
ALLOWED_CUSTOM_SMTP_PORTS = {465, 587}

logger = logging.getLogger(__name__)

_EMAIL_IN_TEXT_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")


@dataclass(frozen=True)
class DeliveryResult:
    accepted: bool
    permanent: bool = False
    error: str = ""


def recipient_log_label(address):
    """Keep recipient addresses out of operational log files."""
    domain = address.rsplit("@", 1)[-1] if "@" in str(address) else "invalid"
    return f"recipient@{domain}"


def sanitize_log_text(text):
    """Mask email addresses in error strings before writing them to logs."""
    return _EMAIL_IN_TEXT_RE.sub(r"recipient@\1", str(text or ""))


def log_action(message, user_id=None):
    prefix = f"[user_id={user_id}] " if user_id else ""
    logger.info(f"{prefix}{message}")


def _clean_header(value):
    return str(value or "").replace("\r", " ").replace("\n", " ").strip()


def _is_forbidden_ip(ip_str):
    ip = ipaddress.ip_address(ip_str)
    candidates = [ip]
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        candidates.append(ip.ipv4_mapped)
    for addr in candidates:
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            return True
    return False


def validate_smtp_target(host, port):
    """
    Prevent SSRF and DNS rebinding by validating all resolved IPv4/IPv6 addresses
    and returning a pinned public IP alongside the original hostname (for TLS SNI).
    """
    host = (host or "").strip()
    if not host or any(ch in host for ch in " \t\r\n/\\@"):
        raise ValueError("Invalid SMTP hostname")
    try:
        port = int(port)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid SMTP port") from exc
    if port not in ALLOWED_CUSTOM_SMTP_PORTS:
        raise ValueError(f"Unsupported SMTP port: {port}")
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(".local"):
        raise ValueError("Blocked local SMTP hostname")

    try:
        addr_infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise OSError(f"Unable to resolve SMTP host: {host}") from exc

    if not addr_infos:
        raise ValueError("SMTP host resolved to no addresses")

    pinned_ip = None
    for _, _, _, _, sockaddr in addr_infos:
        ip_str = sockaddr[0]
        if _is_forbidden_ip(ip_str):
            raise ValueError("Blocked non-public SMTP target address")
        if pinned_ip is None:
            pinned_ip = ip_str
    return host, port, pinned_ip


class _PinnedSMTP(smtplib.SMTP):
    """SMTP client that connects to a pinned IP while preserving hostname for TLS SNI/cert verification."""

    def __init__(self, connect_ip, server_hostname, port, timeout):
        self._connect_ip = connect_ip
        self._server_hostname = server_hostname
        super().__init__(host=server_hostname, port=port, timeout=timeout)

    def _get_socket(self, host, port, timeout):
        return socket.create_connection((self._connect_ip, port), timeout, self.source_address)

    def starttls(self, keyfile=None, certfile=None, context=None):
        self._host = self._server_hostname
        return super().starttls(keyfile=keyfile, certfile=certfile, context=context)


class _PinnedSMTP_SSL(smtplib.SMTP_SSL):
    """SMTPS client that connects to a pinned IP while verifying TLS against the original hostname."""

    def __init__(self, connect_ip, server_hostname, port, timeout, context):
        self._connect_ip = connect_ip
        self._server_hostname = server_hostname
        super().__init__(host=server_hostname, port=port, timeout=timeout, context=context)

    def _get_socket(self, host, port, timeout):
        raw_sock = socket.create_connection((self._connect_ip, port), timeout, self.source_address)
        return self.context.wrap_socket(raw_sock, server_hostname=self._server_hostname)


def _classify_smtp_exception(exc):
    """Distinguish permanent (5xx/auth/config) errors from temporary network/4xx errors."""
    if isinstance(exc, ValueError):
        return True, sanitize_log_text(exc)
    if isinstance(
        exc,
        (
            smtplib.SMTPAuthenticationError,
            smtplib.SMTPRecipientsRefused,
            smtplib.SMTPSenderRefused,
        ),
    ):
        return True, sanitize_log_text(exc)
    if isinstance(exc, smtplib.SMTPResponseException):
        code = getattr(exc, "smtp_code", 0) or 0
        return (500 <= code < 600), sanitize_log_text(exc)
    if isinstance(exc, ssl.SSLCertVerificationError):
        return True, sanitize_log_text(exc)
    # Timeouts, disconnects, OSError, DNS transient failures -> temporary
    return False, sanitize_log_text(exc)


def _send_via_smtp(host, port, username, password, msg, pinned_ip=None):
    """Send a MIME message using TLS (SMTPS on 465 or STARTTLS otherwise) with timeout."""
    ssl_context = ssl.create_default_context()
    if port == 465:
        client_cm = (
            _PinnedSMTP_SSL(pinned_ip, host, port, timeout=SMTP_TIMEOUT, context=ssl_context)
            if pinned_ip
            else smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT, context=ssl_context)
        )
        with client_cm as smtp:
            smtp.login(username, password)
            smtp.send_message(msg)
    else:
        client_cm = (
            _PinnedSMTP(pinned_ip, host, port, timeout=SMTP_TIMEOUT)
            if pinned_ip
            else smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT)
        )
        with client_cm as smtp:
            smtp.ehlo()
            smtp.starttls(context=ssl_context)
            smtp.ehlo()
            smtp.login(username, password)
            smtp.send_message(msg)


def render_email_html(expediteur, message_content, attachments, is_vip=False, anonymous=False):
    html_path = Path("receptiondesing.html")
    if not html_path.exists():
        att_list = (
            "<br>".join(f"- {html_lib.escape(str(name))}" for name, _ in attachments)
            if attachments
            else "No attachment"
        )
        return (
            f"<b>Sender:</b> {html_lib.escape(str(expediteur))}<br>"
            f"<b>Message:</b><br>{html_lib.escape(message_content)}<br>"
            f"<b>Attachments:</b><br>{att_list}"
        )

    with open(html_path, encoding="utf-8") as f:
        html = f.read()

    if anonymous:
        expediteur = "VIP user (anonymous)"

    if attachments:
        att_html = "".join(f"<li>{html_lib.escape(str(name))}</li>" for name, _ in attachments)
    else:
        att_html = "<li>No attachment</li>"

    if not message_content.strip():
        message_content = "<i>No message</i>"
    else:
        message_content = html_lib.escape(message_content).replace("\n", "<br>")

    html = html.replace("{{expediteur}}", html_lib.escape(str(expediteur)))
    html = html.replace("{{message_content}}", message_content)
    html = html.replace("{{attachments_list}}", att_html)
    return html


def _send_email_detailed_sync(
    to_address,
    subject,
    body,
    attachments,
    sender_user=None,
    is_vip=False,
    sender_name_override=None,
    anonymous=False,
):
    try:
        body = body or ""
        attachments = attachments or []

        # Get signature if VIP
        signature = ""
        if is_vip and sender_user:
            with get_db() as conn:
                row = conn.execute(
                    "SELECT signature FROM users WHERE user_id = ?", (sender_user.id,)
                ).fetchone()
                if row and row["signature"]:
                    signature = row["signature"]

        # Check for custom user email
        custom_account = None
        if sender_user:
            with get_db() as conn:
                row = conn.execute(
                    """
                    SELECT email_address, label, encrypted_password
                    FROM user_emails
                    WHERE user_id = ? AND is_primary = 1
                    """,
                    (sender_user.id,),
                ).fetchone()

                if row:
                    try:
                        smtp_host, smtp_port = row["label"].split(":", 1)
                        validated_host, validated_port, pinned_ip = validate_smtp_target(smtp_host, smtp_port)
                        custom_account = {
                            "email": row["email_address"],
                            "password": decrypt_password(row["encrypted_password"]),
                            "host": validated_host,
                            "port": validated_port,
                            "pinned_ip": pinned_ip,
                        }
                        logger.info("📧 Using a custom SMTP account")
                    except Exception as exc:
                        logger.error(f"❌ Rejected custom SMTP config: {sanitize_log_text(exc)}")
                        return DeliveryResult(
                            accepted=False,
                            permanent=isinstance(exc, ValueError),
                            error=f"Custom SMTP configuration error: {sanitize_log_text(exc)}",
                        )

        current_sender_email = custom_account["email"] if custom_account else EMAIL_SENDER
        if not current_sender_email:
            raise ValueError("EMAIL_SENDER must be configured")

        msg = EmailMessage()
        msg["Subject"] = _clean_header(subject) or "Message via BotMailSuper"
        msg["From"] = _clean_header(current_sender_email)
        msg["To"] = _clean_header(to_address)

        if sender_name_override:
            expediteur = sender_name_override
        else:
            expediteur = (
                f"@{sender_user.username}"
                if sender_user and sender_user.username
                else f"user {sender_user.id}"
                if sender_user
                else "BotMailSuper"
            )

        body_is_html = is_html(body)

        if body_is_html:
            html_body = sanitize_email_html(body)
            if signature:
                escaped_sig = html_lib.escape(signature).replace("\n", "<br>")
                html_body = f"{html_body}<hr><p>{escaped_sig}</p>"
            text_body = "You received an HTML message via BotMailSuper."
        else:
            full_body = f"{body}\n\n---\n{signature}" if signature else body
            html_body = render_email_html(
                expediteur, full_body, attachments, is_vip=is_vip, anonymous=anonymous
            )
            text_body = full_body if full_body.strip() else "You received a message via BotMailSuper."

        msg.set_content(text_body, subtype="plain", charset="utf-8")
        msg.add_alternative(html_body, subtype="html", charset="utf-8")

        for filename, content in attachments:
            raw_bytes = bytes(content) if isinstance(content, bytearray) else content
            msg.add_attachment(
                raw_bytes,
                maintype="application",
                subtype="octet-stream",
                filename=_clean_header(filename) or "attachment",
            )

        if custom_account:
            logger.info(
                f"📧 Sending via custom SMTP ({custom_account['host']}:{custom_account['port']})"
            )
            _send_via_smtp(
                custom_account["host"],
                custom_account["port"],
                custom_account["email"],
                custom_account["password"],
                msg,
                pinned_ip=custom_account.get("pinned_ip"),
            )
            log_action(f"✅ Email accepted via custom SMTP for {recipient_log_label(to_address)}")
            return DeliveryResult(accepted=True)

        logger.info(f"📧 Sending email via default SMTP to {recipient_log_label(to_address)}")
        if EMAIL_SENDER is None or EMAIL_PASSWORD is None:
            raise ValueError("EMAIL_SENDER and EMAIL_PASSWORD must not be None")

        _send_via_smtp(SMTP_HOST, SMTP_PORT, EMAIL_SENDER, EMAIL_PASSWORD, msg)
        log_action(f"✅ Email accepted via default SMTP for {recipient_log_label(to_address)}")
        return DeliveryResult(accepted=True)

    except Exception as exc:
        permanent, clean_error = _classify_smtp_exception(exc)
        log_action(f"❌ SMTP error for {recipient_log_label(to_address)}: {clean_error}")
        return DeliveryResult(accepted=False, permanent=permanent, error=clean_error)


def _send_email_sync(
    to_address,
    subject,
    body,
    attachments,
    sender_user=None,
    is_vip=False,
    sender_name_override=None,
    anonymous=False,
):
    return _send_email_detailed_sync(
        to_address, subject, body, attachments, sender_user, is_vip, sender_name_override, anonymous
    ).accepted


def send_email_detailed(
    to_address,
    subject,
    body,
    attachments,
    sender_user=None,
    is_vip=False,
    sender_name_override=None,
    anonymous=False,
):
    """Synchronous entry point returning structured DeliveryResult."""
    return _send_email_detailed_sync(
        to_address, subject, body, attachments, sender_user, is_vip, sender_name_override, anonymous
    )


def send_email(
    to_address,
    subject,
    body,
    attachments,
    sender_user=None,
    is_vip=False,
    sender_name_override=None,
    anonymous=False,
):
    """Synchronous entry point for WSGI workers and scripts (returns bool)."""
    return _send_email_sync(
        to_address, subject, body, attachments, sender_user, is_vip, sender_name_override, anonymous
    )


async def send_email_detailed_async(
    to_address,
    subject,
    body,
    attachments,
    sender_user=None,
    is_vip=False,
    sender_name_override=None,
    anonymous=False,
):
    """Send outside the event loop and return structured DeliveryResult."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        _send_email_detailed_sync,
        to_address,
        subject,
        body,
        attachments,
        sender_user,
        is_vip,
        sender_name_override,
        anonymous,
    )


async def send_email_async(
    to_address,
    subject,
    body,
    attachments,
    sender_user=None,
    is_vip=False,
    sender_name_override=None,
    anonymous=False,
):
    """Send outside the event loop and return the provider's real boolean result."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None,
        _send_email_sync,
        to_address,
        subject,
        body,
        attachments,
        sender_user,
        is_vip,
        sender_name_override,
        anonymous,
    )


async def send_email_task(recipient, subject, message_text, attachments, expediteur, is_vip):
    """Async wrapper for scheduler to use."""
    return await send_email_async(
        recipient,
        subject,
        message_text,
        attachments,
        sender_user=None,
        is_vip=is_vip,
        sender_name_override=expediteur,
    )
