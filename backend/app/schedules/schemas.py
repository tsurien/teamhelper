"""일정·캘린더 요청·응답 모델 (API 설계서 5.8, 6.32~6.35)."""

import uuid
from datetime import date, datetime
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from app.activities.schemas import Activity
from app.core.clock import today_kst
from app.core.schemas import ClockTime, Ref, reject_nulls
from app.schedules.recurrence import format_rule, parse_rule

ScheduleType = Literal[
    "vet",
    "medication",
    "vaccination",
    "grooming",
    "hygiene",
    "walk",
    "exercise",
    "care",
    "training",
    "outing",
    "other",
]
OccurrenceStatus = Literal["planned", "done", "skipped"]
ScheduleTitle = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)
]


def _supported_rule(value: str) -> str:
    return format_rule(parse_rule(value))


def _not_past(value: date) -> date:
    if value < today_kst():
        raise ValueError("past date")
    return value


RecurrenceRule = Annotated[
    str,
    Field(max_length=200, description="RFC 5545. 매일·매주·매월·매년과 간격만 지원"),
    AfterValidator(_supported_rule),
]


class Occurrence(BaseModel):
    """일정 회차 (6.32)"""

    id: uuid.UUID
    schedule_id: uuid.UUID
    title: str
    schedule_type: ScheduleType
    occurs_on: date
    start_time: ClockTime | None
    is_recurring: bool
    recurrence_text: str | None
    status: OccurrenceStatus
    activity: Ref | None
    remind_at: datetime | None


class Schedule(BaseModel):
    """일정 (6.33)"""

    id: uuid.UUID
    title: str
    schedule_type: ScheduleType
    starts_on: date
    start_time: ClockTime | None
    rrule: str | None
    ends_on: date | None
    recurrence_text: str | None
    next_occurs_on: date | None


class CalendarDay(BaseModel):
    """캘린더 날짜 (6.34)"""

    date: date
    activities: list[Activity]
    occurrences: list[Occurrence]


class Calendar(BaseModel):
    """월 캘린더 (6.35). 활동이나 일정이 있는 날짜만 준다."""

    month: str
    days: list[CalendarDay]


class OccurrenceUpdate(BaseModel):
    """일정 회차 수정 요청 (API-071). 이 회차만 바꾼다."""

    title: ScheduleTitle | None = None
    occurs_on: date | None = None
    start_time: ClockTime | None = None
    status: OccurrenceStatus | None = None
    activity_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _required_values(self) -> Self:
        reject_nulls(self, "title", "occurs_on", "status")
        return self


class ScheduleUpdate(BaseModel):
    """일정 전체 수정 요청 (API-073). apply_from 이후의 예정 회차에만 적용한다."""

    title: ScheduleTitle | None = None
    schedule_type: ScheduleType | None = None
    start_time: ClockTime | None = None
    rrule: RecurrenceRule | None = None
    ends_on: date | None = None
    apply_from: Annotated[date, AfterValidator(_not_past)] | None = None

    @model_validator(mode="after")
    def _required_values(self) -> Self:
        reject_nulls(self, "title", "schedule_type", "rrule", "apply_from")
        return self
