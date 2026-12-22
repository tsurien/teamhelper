"""메일 보내기. SMTP 계정이 없으면 로컬에서는 보내지 않고 파일로 남긴다.

남긴 메일 보기: docker compose exec backend python -m app.core.mail
"""

import smtplib
import ssl
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path

from app.core.config import Settings, get_settings

_TIMEOUT_SECONDS = 10


class MailError(Exception):
    """보내지 못했다. 문구에는 주소나 내용을 넣지 않고 원인 종류만 넣는다."""


def _outbox(settings: Settings) -> Path:
    return settings.storage_dir / "dev-mail"


def send_mail(to: str, subject: str, body: str) -> None:
    settings = get_settings()
    if not (settings.smtp_user and settings.smtp_password):
        if settings.app_env == "production":
            raise MailError("not_configured")
        folder = _outbox(settings)
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now(UTC):%Y%m%d-%H%M%S-%f}.txt"
        (folder / name).write_text(f"받는 사람: {to}\n제목: {subject}\n\n{body}\n", "utf-8")
        return

    message = EmailMessage()
    message["From"] = f"크럼비 <{settings.smtp_user}>"
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    try:
        with smtplib.SMTP(
            settings.smtp_host, settings.smtp_port, timeout=_TIMEOUT_SECONDS
        ) as server:
            server.starttls(context=ssl.create_default_context())
            server.login(settings.smtp_user, settings.smtp_password.get_secret_value())
            server.send_message(message)
    except (smtplib.SMTPException, OSError) as error:
        raise MailError(type(error).__name__) from None


if __name__ == "__main__":
    for path in sorted(_outbox(get_settings()).glob("*.txt"))[-5:]:
        print(f"--- {path.stem}\n{path.read_text('utf-8')}")
