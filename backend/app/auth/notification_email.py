"""알림용 이메일의 등록, 수신 확인, 사용 여부 (API-011~014).

수신 확인은 로그인, 계정 복구, 계정 연결에 쓰지 않는다.
"""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import schemas
from app.auth.models import EmailVerification, NotificationSettings, User
from app.core.config import get_settings
from app.core.errors import ApiError
from app.core.jobs import JobContext, JobHandler, enqueue
from app.core.mail import send_mail

MAILS_PER_HOUR = 5
LINK_LIFETIME = timedelta(hours=24)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _view(row: NotificationSettings | None) -> schemas.NotificationSettings:
    return schemas.NotificationSettings(
        email=row.email if row else None,
        email_verified=bool(row and row.email_verified_at),
        email_enabled=bool(row and row.email_enabled),
    )


def read_settings(session: Session, user: User) -> schemas.NotificationSettings:
    return _view(session.get(NotificationSettings, user.id))


def _locked(session: Session, user: User) -> NotificationSettings | None:
    # 처음 저장할 때는 잠글 설정 행이 없으므로 회원 행을 잠근다.
    session.execute(select(User.id).where(User.id == user.id).with_for_update())
    return session.get(NotificationSettings, user.id, populate_existing=True)


def save_email(session: Session, user: User, email: str) -> schemas.NotificationSettings:
    row = _locked(session, user)
    if row and row.email == email and row.email_verified_at:
        return _view(row)

    now = datetime.now(UTC)
    sent = session.scalar(
        select(func.count()).where(
            EmailVerification.user_id == user.id,
            EmailVerification.created_at > now - timedelta(hours=1),
        )
    )
    if (sent or 0) >= MAILS_PER_HOUR:
        raise ApiError("too_many_requests", headers={"Retry-After": "3600"})

    if row is None:
        row = NotificationSettings(user_id=user.id, email_enabled=False)
        session.add(row)
    if row.email != email:
        row.email, row.email_verified_at, row.email_enabled = email, None, False
    verification = EmailVerification(
        user_id=user.id,
        email=email,
        # 링크에 넣을 값은 작업자가 메일을 보낼 때 만든다. 그 전에는 아무도 모르는 값을 둔다.
        token_hash=_hash(secrets.token_urlsafe(32)),
        expires_at=now + LINK_LIFETIME,
    )
    session.add(verification)
    session.flush()
    enqueue(session, "verification_email", {"verification_id": str(verification.id)}, user.id)
    session.commit()
    return _view(row)


def _send_verification(session: Session, payload: dict[str, Any], context: JobContext) -> None:
    row = session.get(EmailVerification, uuid.UUID(payload["verification_id"]))
    settings = session.get(NotificationSettings, row.user_id) if row else None
    if row is None or row.used_at or settings is None or settings.email != row.email:
        return
    token = secrets.token_urlsafe(32)
    row.token_hash = _hash(token)
    session.flush()
    # 주소창의 # 뒤 값은 서버로 전송되지 않아 접속 기록에 남지 않는다.
    link = f"{get_settings().app_base_url.rstrip('/')}/notification-email#token={token}"
    send_mail(
        row.email,
        "[크럼비] 알림을 받을 이메일을 확인해 주세요",
        "크럼비 알림을 이 주소로 받으려면 아래 링크를 열고 확인 버튼을 눌러 주세요.\n\n"
        f"{link}\n\n"
        "링크는 24시간 동안 한 번만 쓸 수 있어요. 요청한 적이 없다면 이 메일을 무시해 주세요.",
    )


VERIFICATION_EMAIL = JobHandler(run=_send_verification)


def verify(session: Session, token: str) -> None:
    now = datetime.now(UTC)
    row = session.scalar(
        select(EmailVerification)
        .where(EmailVerification.token_hash == _hash(token))
        .with_for_update()
    )
    settings = session.get(NotificationSettings, row.user_id, with_for_update=True) if row else None
    if (
        row is None
        or row.used_at
        or row.expires_at <= now
        or settings is None
        or settings.email != row.email
    ):
        raise ApiError("invalid_token")
    row.used_at = now
    settings.email_verified_at = now
    session.commit()


def set_enabled(session: Session, user: User, enabled: bool) -> schemas.NotificationSettings:
    row = _locked(session, user)
    if enabled and not (row and row.email_verified_at):
        raise ApiError("invalid_status", "이메일 수신 확인을 먼저 마쳐 주세요.")
    if row:
        row.email_enabled = enabled
        session.commit()
    return _view(row)
