"""받은 알림 API (API-076~079, 090, 091). 반려동물이 없는 회원도 쓸 수 있다."""

import uuid
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from app.chat.check_in import conversation_of
from app.core.db import SessionDep
from app.core.errors import error_responses
from app.core.schemas import CursorDep, Page, Ref
from app.core.security import CurrentUser
from app.notifications import models, service

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


class Notification(BaseModel):
    """받은 알림 (6.38)"""

    id: uuid.UUID
    notification_type: Literal["schedule", "anniversary", "inactive", "stats_report"]
    report_period: Literal["week", "month"] | None  # 리포트 알림이 여는 기간
    pet_id: uuid.UUID | None
    title: str
    body: str
    target: Ref | None
    target_date: date | None
    is_read: bool
    email_status: Literal["none", "pending", "sent", "failed", "cancelled"]
    created_at: datetime


class UnreadCount(BaseModel):
    """읽지 않은 알림 수 (6.39)"""

    count: int


def _report_period(row: models.Notification) -> Literal["week", "month"] | None:
    if row.notification_type != "stats_report":
        return None
    return "month" if row.dedupe_key.startswith("report:month:") else "week"


def _target(row: models.Notification) -> Ref | None:
    if talk := conversation_of(row.dedupe_key):
        return Ref(type="conversation", id=talk, date=None)
    if row.occurrence_id:
        return Ref(type="occurrence", id=row.occurrence_id, date=row.target_date)
    return None


@router.get(
    "",
    response_model=Page[Notification],
    summary="받은 알림 조회 (API-076)",
    responses=error_responses("validation_error", access="USER"),
)
def list_notifications(
    user: CurrentUser, page: CursorDep, session: SessionDep
) -> Page[Notification]:
    rows, next_cursor = service.list_notifications(session, user, page)
    items = [
        Notification(
            id=row.id,
            notification_type=row.notification_type,
            report_period=_report_period(row),
            pet_id=row.pet_id,
            title=row.title,
            body=row.body,
            target=_target(row),
            target_date=row.target_date,
            is_read=row.read_at is not None,
            email_status=email_status or "none",
            created_at=row.created_at,
        )
        for row, email_status in rows
    ]
    return Page[Notification](items=items, next_cursor=next_cursor)


@router.get(
    "/unread-count",
    response_model=UnreadCount,
    summary="읽지 않은 알림 수 조회 (API-077)",
    responses=error_responses(access="USER"),
)
def read_unread_count(user: CurrentUser, session: SessionDep) -> UnreadCount:
    return UnreadCount(count=service.count_unread(session, user))


@router.put(
    "/read",
    status_code=204,
    summary="모든 알림 읽음 처리 (API-079)",
    responses=error_responses(access="USER", writes=True),
)
def read_all(user: CurrentUser, session: SessionDep) -> None:
    service.mark_all_read(session, user)


@router.put(
    "/{notification_id}/read",
    status_code=204,
    summary="알림 읽음 처리 (API-078)",
    responses=error_responses(access="OWNER", writes=True),
)
def read_one(notification_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    service.mark_read(session, user, notification_id)


@router.delete(
    "/{notification_id}",
    status_code=204,
    summary="알림 삭제 (API-090)",
    responses=error_responses(access="OWNER", writes=True),
)
def delete_one(notification_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    service.delete_one(session, user, notification_id)


@router.delete(
    "",
    status_code=204,
    summary="모든 알림 삭제 (API-091)",
    responses=error_responses(access="USER", writes=True),
)
def delete_all(user: CurrentUser, session: SessionDep) -> None:
    service.delete_all(session, user)
