"""Email delivery. ``SMTPSender`` works with Gmail (App Password) or any SMTP
provider; ``FileSender`` writes .eml files for local testing. Add another
provider by subclassing ``EmailSender`` and registering it in ``get_sender``.
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from .config import Secrets, Settings
from .utils import retry

log = logging.getLogger(__name__)


class EmailError(RuntimeError):
    pass


def build_message(
    *,
    sender: str,
    sender_name: str,
    recipients: list[str],
    subject: str,
    text: str,
    html: str | None = None,
    attachment: tuple[str, str] | None = None,   # (filename, html content)
) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((sender_name, sender))
    msg["To"] = ", ".join(recipients)
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    msg["Date"] = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000")
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    if attachment:
        filename, content = attachment
        msg.add_attachment(content.encode("utf-8"), maintype="text", subtype="html", filename=filename)
    return msg


class EmailSender:
    def __init__(self, settings: Settings, secrets: Secrets) -> None:
        self.settings = settings
        self.secrets = secrets

    def send(self, msg: EmailMessage) -> None:
        raise NotImplementedError


class SMTPSender(EmailSender):
    def send(self, msg: EmailMessage) -> None:
        missing = self.secrets.missing_for_email()
        if missing:
            raise EmailError("Missing email secrets: " + ", ".join(missing))
        attempts = int(self.settings.get("email.max_retries", 3))
        retry(attempts=attempts, base_delay=5, exceptions=(smtplib.SMTPException, OSError))(self._send_once)(msg)
        log.info("Email sent to %d recipient(s)", len(msg["To"].split(",")))

    def _send_once(self, msg: EmailMessage) -> None:
        host = self.settings.get("email.smtp_host", "smtp.gmail.com")
        port = int(self.settings.get("email.smtp_port", 465))
        context = ssl.create_default_context()
        try:
            if self.settings.get("email.use_ssl", True):
                server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, context=context, timeout=60)
            else:
                server = smtplib.SMTP(host, port, timeout=60)
                server.starttls(context=context)
            with server:
                server.login(self.secrets.sender_email or "", self.secrets.sender_password or "")
                server.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            # Not retryable - and never include the credentials in the error.
            raise EmailError("SMTP login failed. For Gmail, use a 16-character App Password "
                             "(Google Account > Security > App passwords), not your normal password.") from exc


class FileSender(EmailSender):
    """Writes the email to output/ instead of sending it (email.provider: file)."""

    def send(self, msg: EmailMessage) -> None:
        out = self.settings.root / self.settings.get("newsletter.output_dir", "output")
        out.mkdir(parents=True, exist_ok=True)
        path = Path(out) / f"email-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.eml"
        path.write_bytes(bytes(msg))
        log.info("Email written to %s (file provider - not sent)", path)


def get_sender(settings: Settings, secrets: Secrets) -> EmailSender:
    provider = settings.get("email.provider", "smtp")
    if provider == "smtp":
        return SMTPSender(settings, secrets)
    if provider == "file":
        return FileSender(settings, secrets)
    raise ValueError(f"Unknown email provider {provider!r}")
