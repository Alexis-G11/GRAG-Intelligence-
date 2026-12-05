from email.message import EmailMessage
import smtplib
from urllib.parse import quote

from app.core.config import settings


def email_delivery_configured() -> bool:
    return bool(settings.smtp_host and settings.smtp_from_email)


def send_verification_email(recipient: str, full_name: str, token: str) -> None:
    if not email_delivery_configured():
        raise RuntimeError("Email delivery is not configured")

    verification_url = f"{settings.web_origin.rstrip('/')}/?verify={quote(token, safe='')}"
    message = EmailMessage()
    message["Subject"] = "Verify your GRAG Intelligence account"
    message["From"] = settings.smtp_from_email
    message["To"] = recipient
    message.set_content(
        f"Hello {full_name},\n\n"
        "Please verify your email address to activate your GRAG Intelligence account.\n\n"
        f"{verification_url}\n\n"
        "This link expires in 24 hours. If you did not create this account, you can ignore this message."
    )

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as server:
        server.ehlo()
        if settings.smtp_use_tls:
            server.starttls()
            server.ehlo()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)
