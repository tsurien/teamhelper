"""받은 알림의 조회, 읽음 처리, 삭제. 알림을 지워도 원래 일정과 기록은 남는다."""

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, tuple_, update
from sqlalchemy.orm import Session

from app.auth.models import User
from app.core.errors import ApiError
from app.core.pagination import decode_cursor, split_page
from app.core.schemas import CursorQuery
from app.notifications.models import Notification, OutboundEmail

KEEP_FOR = timedelta(days=30)


def _mine(user: User):
    """정리 작업이 늦어져도 30일이 지난 알림은 보이지 않는다."""
    return (
        Notification.user_id == user.id,
        Notification.created_at > datetime.now(UTC) - KEEP_FOR,
    )


def list_notifications(
    session: Session, user: User, page: CursorQuery
) -> tuple[Sequence[tuple[Notification, str | None]], str | None]:
    query = (
        select(Notification, OutboundEmail.status)
        .outerjoin(OutboundEmail, OutboundEmail.id == Notification.email_id)
        .where(*_mine(user))
    )
    if page.cursor:
        position = decode_cursor(page.cursor, datetime.fromisoformat)
        query = query.where(tuple_(Notification.created_at, Notification.id) < position)
    rows = session.execute(
        query.order_by(Notification.created_at.desc(), Notification.id.desc()).limit(page.limit + 1)
    ).all()
    return split_page(
        [(row, status) for row, status in rows],
        page.limit,
        lambda pair: (pair[0].created_at.isoformat(), pair[0].id),
    )


def count_unread(session: Session, user: User) -> int:
    return (
        session.scalar(select(func.count()).where(*_mine(user), Notification.read_at.is_(None)))
        or 0
    )


def mark_read(session: Session, user: User, notification_id: uuid.UUID) -> None:
    """다시 읽어도 처음 확인한 시각을 유지한다."""
    found = session.scalar(
        update(Notification)
        .where(Notification.id == notification_id, Notification.user_id == user.id)
        .values(read_at=func.coalesce(Notification.read_at, func.now()))
        .returning(Notification.id)
    )
    if found is None:
        raise ApiError("not_found")
    session.commit()


def mark_all_read(session: Session, user: User) -> None:
    session.execute(
        update(Notification)
        .where(Notification.user_id == user.id, Notification.read_at.is_(None))
        .values(read_at=func.now())
    )
    session.commit()


def delete_one(session: Session, user: User, notification_id: uuid.UUID) -> None:
    found = session.scalar(
        delete(Notification)
        .where(Notification.id == notification_id, Notification.user_id == user.id)
        .returning(Notification.id)
    )
    if found is None:
        raise ApiError("not_found")
    session.commit()


def delete_all(session: Session, user: User) -> None:
    session.execute(delete(Notification).where(Notification.user_id == user.id))
    session.commit()
