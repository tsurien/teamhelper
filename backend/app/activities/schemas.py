"""활동 요청·응답 모델 (API 설계서 5.4, 6.15)."""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, StringConstraints, model_validator

from app.core.schemas import ActivityType, ClockTime, PastDate, Ref, reject_nulls

TimeOfDay = Literal["morning", "afternoon", "evening"]


class Activity(BaseModel):
    """활동 (6.15)"""

    id: uuid.UUID
    activity_type: ActivityType
    title: str
    description: str | None
    occurred_on: date
    date_source: Literal["user", "posting_default", "document"]
    time_of_day: TimeOfDay | None
    occurred_time: ClockTime | None
    posted_at: datetime
    input_source: Literal["text", "voice", "document"]
    feed_posts: list[Ref]


class ActivityUpdate(BaseModel):
    """활동 수정 요청 (API-030). 보낸 필드만 바꾼다."""

    activity_type: ActivityType | None = None
    title: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] | None
    ) = None
    description: (
        Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None
    ) = None
    occurred_on: PastDate | None = None
    time_of_day: TimeOfDay | None = None
    occurred_time: ClockTime | None = None

    @model_validator(mode="after")
    def _required_values(self) -> Self:
        reject_nulls(self, "activity_type", "title", "occurred_on")
        return self
