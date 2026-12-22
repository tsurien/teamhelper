"""보내기 전인 알림 메일에서 지운 일정을 뺀다."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.notifications.models import Notification, OutboundEmail


def drop_unsent(session: Session, occurrence_ids: Sequence[uuid.UUID]) -> None:
    """같은 메일에 다른 일정이 남으면 그 일정만 빼고, 남지 않으면 메일을 취소한다(API-074)."""
    if not occurrence_ids:
        return
    emails = session.scalars(
        select(OutboundEmail)
        .where(
            OutboundEmail.status == "pending",
            OutboundEmail.id.in_(
                select(Notification.email_id).where(Notification.occurrence_id.in_(occurrence_ids))
            ),
        )
        .with_for_update()
    ).all()
    for email in emails:
        bundled = session.scalars(
            select(Notification).where(Notification.email_id == email.id)
        ).all()
        dropped = [row for row in bundled if row.occurrence_id in occurrence_ids]
        if len(dropped) == len(bundled):
            email.status = "cancelled"
        else:
            for row in dropped:
                row.email_id = None
    session.flush()
