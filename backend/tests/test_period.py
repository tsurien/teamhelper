"""기간을 말한 반복 일정은 AI가 종료일을 빠뜨려도 끝난다."""

from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai.fakes import fake_ai_services
from app.ai.provider import get_ai_services
from app.ai.schemas import ExtractedSchedule, RecordExtraction
from app.chat.period import last_day
from app.core.clock import today_kst
from app.main import app
from app.schedules.models import Schedule, ScheduleOccurrence
from tests.conftest import Member

START = date(2026, 12, 29)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("일주일 동안 아침저녁으로 약 먹여야 해", date(2027, 1, 4)),
        ("3일간 약 먹여야 해", date(2026, 12, 31)),
        ("5일치 약 받아왔어. 매일 먹여야 해", date(2027, 1, 2)),
        ("2주 동안 매일 안약 넣기", date(2027, 1, 11)),
        ("한 달 동안 매일 약", date(2027, 1, 28)),
        ("하루 동안만", date(2026, 12, 29)),
        ("매일 약 먹여야 해", None),
        ("3일 동안 기침했어. 매일 약 먹여야 해", None),
        ("3일 동안은 하루 두 번, 4일 동안은 한 번", None),
        ("일주일에 한 번 목욕", None),
        ("29일에 병원", None),
    ],
)
def test_period_is_read_only_when_it_is_clear(text: str, expected: date | None):
    assert last_day(text, START) == expected


class _Forgets:
    """실제 AI처럼 종료일을 빠뜨린다."""

    def extract(self, text: str, context: object) -> RecordExtraction:
        return RecordExtraction(
            schedules=[
                ExtractedSchedule(title=title, schedule_type="medication", rrule="FREQ=DAILY")
                for title in ("아침 약 먹이기", "저녁 약 먹이기")
            ]
        )


def test_a_week_of_medicine_ends_after_a_week(member: Member, db: Session):
    services = replace(fake_ai_services(), record_extractor=_Forgets())
    app.dependency_overrides[get_ai_services] = lambda: services
    try:
        reply = member.say(member.talk(), "일주일 동안 아침저녁으로 약 먹여야 해")
    finally:
        app.dependency_overrides.pop(get_ai_services)
    last = today_kst() + timedelta(days=6)
    rows = db.execute(
        select(Schedule.ends_on, func.count(ScheduleOccurrence.id))
        .join(ScheduleOccurrence, ScheduleOccurrence.schedule_id == Schedule.id)
        .where(Schedule.pet_id == member.pet_id)
        .group_by(Schedule.id)
    ).all()
    assert [tuple(row) for row in rows] == [(last, 7), (last, 7)]
    details = reply["assistant_message"]["cards"][0]["details"]
    assert {"label": "종료일", "value": last.isoformat(), "badge": None} in details
