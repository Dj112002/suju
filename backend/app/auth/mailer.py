"""Password-reset email through YOUR OWN Gmail (no third-party mail service).

Settings -> "Password reset email": your Gmail address + a Gmail **app password**
(Google Account -> Security -> 2-Step Verification -> App passwords; 16 letters).
Both are kept in the OS Keychain (service "suju", like the reconcile admin keys),
never in files, the database or logs. The app password is never sent back to the browser.

"Forgot password?" -> "Email me a reset code" sends the code from your address to
your address over TLS (smtp.gmail.com:465). That needs internet; the reset-code file
(app/auth/reset.py) keeps working offline.
"""

from __future__ import annotations

import re
import smtplib
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

KEYRING_SERVICE = "suju"
ADDRESS_KEY = "reset-email-address"
APP_PASSWORD_KEY = "reset-email-app-password"
SMTP_TIMEOUT_S = 20

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[A-Za-z]{2,}$")


class MailError(Exception):
    """Sending failed; the message is safe to show (no secrets in it)."""


@dataclass(frozen=True)
class EmailConfig:
    address: str
    app_password: str


def clean_app_password(value: str) -> str:
    """Google shows app passwords as 'abcd efgh ijkl mnop'; spaces don't matter."""
    return "".join(value.split())


def valid_address(address: str) -> bool:
    return bool(_EMAIL.match(address))


def mask(address: str) -> str:
    """'junaid@gmail.com' -> 'j•••@gmail.com' (shown on the logged-out reset page)."""
    name, _, domain = address.partition("@")
    return f"{name[:1]}•••@{domain}"


def load_config() -> EmailConfig | None:
    try:
        address = keyring.get_password(KEYRING_SERVICE, ADDRESS_KEY)
        password = keyring.get_password(KEYRING_SERVICE, APP_PASSWORD_KEY)
    except KeyringError:
        return None
    if not address or not password:
        return None
    return EmailConfig(address, password)


def save_config(address: str, app_password: str) -> None:
    keyring.set_password(KEYRING_SERVICE, ADDRESS_KEY, address)
    keyring.set_password(KEYRING_SERVICE, APP_PASSWORD_KEY, clean_app_password(app_password))


def delete_config() -> None:
    for key in (ADDRESS_KEY, APP_PASSWORD_KEY):
        try:
            keyring.delete_password(KEYRING_SERVICE, key)
        except PasswordDeleteError:
            pass


# send_mail(config, subject, body, host, port). The app keeps it in app.state.send_mail
# so tests can swap in a fake that sends nothing.
SendMail = Callable[[EmailConfig, str, str, str, int], None]


def send_mail(config: EmailConfig, subject: str, body: str, host: str, port: int) -> None:
    """Send `body` from your address to your address (TLS from the first byte)."""
    msg = EmailMessage()
    msg["From"] = config.address
    msg["To"] = config.address
    msg["Subject"] = subject
    msg.set_content(body)
    logging_in = False
    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, context=context, timeout=SMTP_TIMEOUT_S) as smtp:
            logging_in = True
            smtp.login(config.address, config.app_password)
            logging_in = False
            smtp.send_message(msg)
    except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as exc:
        # Gmail often just hangs up on a wrong app password instead of answering 535.
        if isinstance(exc, smtplib.SMTPAuthenticationError) or logging_in:
            raise MailError(
                "Gmail didn't accept the address / app password. Check them in Settings "
                "(an app password is 16 letters, not your normal Gmail password)."
            ) from exc
        raise MailError("Couldn't send the email (no internet, or Gmail is unreachable).") from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError("Couldn't send the email (no internet, or Gmail is unreachable).") from exc


def reset_email_body(code: str, minutes: str) -> str:
    return (
        f"Your SuJu password reset code is:\n\n    {code}\n\n"
        f"Type it on the SuJu reset page within {minutes} minutes. It works once.\n"
        "If you didn't ask for this, ignore this email: nothing changes without the code.\n"
    )
