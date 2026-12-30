"""말로 취소한 기록을 지운다. 지우기 전에 꼭 한 번 확인한다.

활동을 지우면 글만 있는 게시물도 함께 지운다. 사진이 있는 게시물은 남기고 연결만 푼다.
"""

import uuid

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.feed.models import FeedPost, Photo
from app.health.models import HealthNote, WeightMeasurement
from app.notifications.outbox import drop_unsent
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence

_MODELS = {
    "activity": Activity,
    "health_note": HealthNote,
    "schedule": Schedule,
    "weight": WeightMeasurement,
}


def remove(session: Session, pet: Pet, key: str) -> bool:
    """이미 없으면 False. 부른 쪽에서 commit한다."""
    kind, _, record_id = key.partition(":")
    row = session.scalar(
        select(_MODELS[kind])
        .where(_MODELS[kind].id == uuid.UUID(record_id), _MODELS[kind].pet_id == pet.id)
        .with_for_update()
    )
    if row is None:
        return False
    if kind == "schedule":
        ids = select(ScheduleOccurrence.id).where(ScheduleOccurrence.schedule_id == row.id)
        drop_unsent(session, session.scalars(ids).all())
    elif kind == "activity":
        has_photo = exists().where(Photo.post_id == FeedPost.id)
        for post in session.scalars(
            select(FeedPost).where(FeedPost.activity_id == row.id, ~has_photo)
        ):
            session.delete(post)
        session.flush()
    session.delete(row)
    session.flush()
    return True
