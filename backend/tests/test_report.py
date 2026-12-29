"""주간·월간 리포트: 세기, 한마디, 알림."""

import io
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.errors import AiTimeoutError
from app.ai.fakes import fake_ai_services
from app.ai.schemas import ReportFacts, ReportRecord
from app.core.clock import KST, today_kst
from app.core.jobs import JobContext
from app.core.storage import LocalStorage
from app.feed.models import FeedPost
from app.health.models import WeightMeasurement
from app.notifications import reminders
from app.pets.models import Pet
from app.stats import report
from app.stats.models import StatsReport
from app.stats.service import period_bounds
from app.worker import run_pending
from tests.conftest import Member

THIS_WEEK = period_bounds("week", today_kst())[0]
LAST_WEEK = THIS_WEEK - timedelta(days=7)
MONDAY = datetime.combine(THIS_WEEK, time(6), KST)


class _Writer:
    def __init__(self, line: str | Exception | None) -> None:
        self.line, self.calls = line, []

    def write(self, facts: ReportFacts) -> str | None:
        self.calls.append(facts)
        if isinstance(self.line, Exception):
            raise self.line
        return self.line


@pytest.fixture
def work(engine: Engine, storage: LocalStorage) -> Callable[..., _Writer]:
    def run(line: str | Exception | None = None) -> _Writer:
        writer = _Writer(line)
        ai = replace(fake_ai_services(), report_writer=writer)
        run_pending(engine, JobContext(ai=ai, storage=storage))
        return writer

    return run


@pytest.fixture
def last_week(member: Member, db: Session) -> Member:
    """지난주에 산책 두 번, 병원 한 번, 몸무게 두 번."""
    talk = member.talk()
    for words in ("한강공원에서 40분 산책했어", "한강공원 또 산책했어", "병원 다녀왔어"):
        member.say(talk, words)
    for days, kg in ((20, "4.1"), (-1, "4.2")):
        day = LAST_WEEK - timedelta(days=days)
        pet = db.get_one(Pet, uuid.UUID(member.pet_id))
        db.add(
            WeightMeasurement(
                user_id=pet.user_id,
                pet_id=pet.id,
                measured_on=day,
                weight_kg=Decimal(kg),
                source="chat",
            )
        )
    _move(db, member)
    return member


def _move(db: Session, member: Member, days: int = 1) -> None:
    pet_id = uuid.UUID(member.pet_id)
    for row in db.scalars(select(Activity).where(Activity.pet_id == pet_id)):
        row.occurred_on = LAST_WEEK + timedelta(days=days)
    for post in db.scalars(select(FeedPost).where(FeedPost.pet_id == pet_id)):
        post.activity_date = LAST_WEEK + timedelta(days=days)
    db.commit()


def _report(member: Member, day: Any = LAST_WEEK, period: str = "week") -> Any:
    response = member.get(
        f"/pets/{member.pet_id}/stats/report", period=period, date=day.isoformat()
    )
    assert response.status_code == 200, response.text
    return response.json()


def _inbox(member: Member) -> list[dict[str, Any]]:
    rows = member.get("/notifications").json()["items"]
    return [row for row in rows if row["notification_type"] == "stats_report"]


def test_numbers_come_from_records(last_week: Member):
    found = _report(last_week)
    assert found["counts"] == {"walk": 2, "vet": 1, "grooming": 0}
    assert (found["walk_minutes"], found["timed_walks"]) == (40, 1)
    assert (found["place"], found["place_visits"]) == ("한강공원", 2)
    assert found["weight"] == {"weight_kg": 4.2, "previous_kg": 4.1}
    assert found["is_finished"] and found["is_writing"]
    assert found["line"] == "산책 2번이 차곡차곡 쌓인 한 주예요."


def test_no_records_means_no_report(member: Member):
    member.say(member.talk(), "오늘 정말 귀여웠어")
    assert _report(member, today_kst()) is None


def test_line_is_written_once(last_week: Member, work: Callable[..., _Writer]):
    work()  # 다른 테스트가 남긴 작업
    _report(last_week)
    line = "한강공원을 함께 걷던 초코가 떠오르는 한 주였어요. 다정한 시간이었어요."
    writer = work(line)
    [facts] = writer.calls
    assert not any("병원" in record.text for record in facts.records)
    found = _report(last_week)
    assert (found["line"], found["is_writing"]) == (line, False)
    assert work(line).calls == []


def test_line_is_written_again_when_records_change(
    last_week: Member, db: Session, work: Callable[..., _Writer]
):
    _report(last_week)
    work("한강공원을 함께 걷던 초코가 떠오르는 한 주였어요.")
    last_week.say(last_week.talk(), "공원에서 30분 산책했어")
    _move(db, last_week)
    assert _report(last_week)["is_writing"]
    assert len(work("초코와 걷던 길이 떠오르는 한 주였어요.").calls) == 1


@pytest.mark.parametrize(
    "line",
    [
        None,
        AiTimeoutError(),
        "한강공원을 9번이나 걸은 한 주였어요.",
        "보라매공원을 함께 걸은 한 주였어요.",
        "지난주보다 산책이 늘어난 한 주였어요.",
        "초코가 아주 건강해 보이는 한 주였어요.",
        "이번 주에는 어디를 걸어 볼까요?",
    ],
)
def test_unsafe_line_is_replaced(
    line: str | Exception | None, last_week: Member, work: Callable[..., _Writer]
):
    _report(last_week)
    work(line)
    found = _report(last_week)
    assert (found["line"], found["is_writing"]) == ("산책 2번이 차곡차곡 쌓인 한 주예요.", False)


def test_unfinished_week_does_not_use_ai(member: Member, work: Callable[..., _Writer]):
    member.say(member.talk(), "공원에서 40분 산책했어")
    found = _report(member, today_kst())
    assert not found["is_finished"] and not found["is_writing"]
    assert work("다정한 한 주였어요. 고마워요.").calls == []


def test_photos_are_shown(
    member: Member, db: Session, engine: Engine, storage: LocalStorage, work: Callable[..., _Writer]
):
    output = io.BytesIO()
    Image.new("RGB", (60, 40), "green").save(output, "JPEG")
    files = [("files", ("a.jpg", output.getvalue()))]
    upload = member.send("POST", f"/pets/{member.pet_id}/photo-uploads", files=files, data={})
    body = {
        "content": "산책했어",
        "input_source": "text",
        "photo_upload_id": upload.json()["id"],
    }
    member.post(f"/conversations/{member.talk()}/messages", body)
    work()
    [photo] = _report(member, today_kst())["photos"]
    path = photo["thumbnail_url"].removeprefix("/api/v1")
    assert member.get(path).status_code == 200


def test_notice_comes_once(last_week: Member, engine: Engine, work: Callable[..., _Writer]):
    for days in (0, 1):
        reminders.enqueue_daily(engine, MONDAY + timedelta(days=days))
        work()
    [notice] = [row for row in _inbox(last_week) if row["report_period"] == "week"]
    assert notice["title"] == "초코의 지난주 이야기가 도착했어요"
    assert notice["body"] == "산책 2번 · 병원 1번"
    assert notice["target_date"] == LAST_WEEK.isoformat()
    assert notice["email_status"] == "none"


def test_notice_is_not_sent_for_empty_or_farewell(
    last_week: Member,
    new_member: Callable[..., Member],
    engine: Engine,
    work: Callable[..., _Writer],
):
    empty = new_member()
    last_week.say(last_week.talk(), "초코가 무지개다리를 건넜어")
    reminders.enqueue_daily(engine, MONDAY)
    work()
    assert _inbox(empty) == [] and _inbox(last_week) == []
    assert _report(last_week) is None


def test_days_and_spelled_counts_are_checked():
    facts = ReportFacts(
        period="week",
        pet_name="초코",
        walks=3,
        walk_minutes=None,
        place=None,
        groomings=0,
        records=[ReportRecord(day="목요일", text="낙엽 냄새를 맡았어")],
        previous="초코와 함께 걸은 한 주였어요.",
    )
    safe = lambda line: report.is_safe_line(line, facts)  # noqa: E731
    assert safe("목요일엔 낙엽 앞에서 한참 머물렀어요.")
    assert safe("초코와 세 번 나란히 걸었어요.")
    assert not safe("금요일엔 낙엽 앞에서 한참 머물렀어요.")
    assert not safe("초코와 다섯 번 나란히 걸었어요.")
    assert not safe("초코와 함께 걸은 한 주였어요.")


def test_last_line_is_given_to_avoid_repeating(
    last_week: Member, db: Session, work: Callable[..., _Writer]
):
    before = LAST_WEEK - timedelta(days=7)
    pet_id = uuid.UUID(last_week.pet_id)
    db.add(StatsReport(pet_id=pet_id, period="week", start_date=before, line="지난 문장이에요."))
    db.commit()
    work()
    _report(last_week)
    [facts] = work().calls
    assert facts.previous == "지난 문장이에요."
    assert {record.day for record in facts.records} == {"화요일"}


def test_due_periods():
    def found(day: str) -> list[tuple[str, str]]:
        rows = report.due_periods(datetime.fromisoformat(day).date())
        return [(period, start.isoformat()) for period, start, _ in rows]

    assert found("2026-12-28") == [("week", "2026-12-21")]
    assert found("2026-12-31") == []
    assert found("2027-01-01") == [("month", "2026-12-01")]
    assert found("2027-03-01") == [("week", "2027-02-22"), ("month", "2027-02-01")]


def test_other_member_cannot_read(last_week: Member, new_member: Callable[..., Member]):
    path = f"/pets/{last_week.pet_id}/stats/report"
    assert new_member().get(path, period="week").status_code == 404
