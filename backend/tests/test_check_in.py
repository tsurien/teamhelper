"""접속했을 때 먼저 묻기: 묻는 시점, 한 번만 묻기, 답에 따른 저장."""

import uuid
from collections.abc import Callable
from datetime import datetime, time, timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.auth.models import User
from app.chat import check_in
from app.core.clock import KST, today_kst
from app.feed.models import FeedPost
from app.pets.models import Pet
from app.schedules import service
from app.schedules.models import ScheduleOccurrence
from tests.conftest import Member

Make = Callable[..., uuid.UUID]


@pytest.fixture
def make(member: Member, db: Session) -> Make:
    """오늘로부터 days일 뒤의 일정을 만들고 회차 ID를 준다."""

    def create(title: str = "슬개골 진료", kind: str = "vet", days: int = 0, **values: Any):
        pet = db.get_one(Pet, uuid.UUID(member.pet_id))
        options: dict[str, Any] = {"start_time": None, "rrule": None, "ends_on": None} | values
        schedule = service.create_schedule(
            db,
            pet,
            created_by=pet.user_id,
            title=title,
            schedule_type=kind,
            starts_on=today_kst() + timedelta(days=days),
            source_message_id=None,
            now=datetime.now(KST) - timedelta(days=3),
            **options,
        )
        db.commit()
        return db.scalars(
            select(ScheduleOccurrence.id).where(ScheduleOccurrence.schedule_id == schedule.id)
        ).one()

    return create


def _check(member: Member) -> dict[str, Any] | None:
    response = member.post(f"/pets/{member.pet_id}/check-in")
    assert response.status_code == 200, response.text
    return response.json()["check_in"]


def _press(member: Member, found: dict[str, Any], label: str) -> list[dict[str, Any]]:
    talk = found["conversation_id"]
    [message] = member.get(f"/conversations/{talk}/messages").json()["items"]
    [card] = message["cards"]
    action = next(item["id"] for item in card["actions"] if item["label"] == label)
    reply = member.post(f"/conversations/{talk}/actions", {"action_id": action})
    assert reply.status_code == 200, reply.text
    return reply.json()["assistant_message"]["cards"]


def _rows(db: Session, member: Member, model: type) -> list[Any]:
    db.expire_all()
    return list(db.scalars(select(model).where(model.pet_id == uuid.UUID(member.pet_id))))


def test_visit_is_asked_in_chat_and_saved(member: Member, make: Make, db: Session):
    occurrence_id = make()
    found = _check(member)
    assert found and (found["kind"], found["title"]) == ("ask", "오늘 병원 다녀오셨나요?")
    assert "슬개골" not in found["title"] + found["body"]
    listed = member.get("/conversations").json()["items"]
    assert [row["title"] for row in listed] == ["오늘 병원 다녀오셨나요?"]
    [bell] = member.get("/notifications").json()["items"]
    assert bell["target"] == {"type": "conversation", "id": found["conversation_id"], "date": None}
    assert "슬개골" not in bell["title"] + bell["body"]

    saved, question = _press(member, found, "네, 다녀왔어요")
    assert saved["kind"] == "saved" and question["title"] == "병원에서 무엇을 했어요?"
    [activity] = _rows(db, member, Activity)
    row = db.get_one(ScheduleOccurrence, occurrence_id)
    assert (row.status, row.activity_id) == ("done", activity.id)
    assert activity.occurred_on == today_kst()
    assert [post.content for post in _rows(db, member, FeedPost)] == ["병원 다녀왔어요"]
    assert _check(member) is None


def test_unanswered_question_is_kept_not_repeated(member: Member, make: Make):
    make()
    assert _check(member) == _check(member)
    assert len(member.get("/conversations").json()["items"]) == 1
    assert len(member.get("/notifications").json()["items"]) == 1


def test_not_yet_saves_nothing_and_ends(member: Member, make: Make, db: Session):
    occurrence_id = make()
    [card] = _press(member, _check(member), "아직이에요")
    assert card["kind"] == "notice"
    assert _rows(db, member, Activity) == []
    assert db.get_one(ScheduleOccurrence, occurrence_id).status == "planned"
    assert _check(member) is None


@pytest.mark.parametrize("answer", ["네", "응 다녀왔어", "잘 다녀왔어요!", "병원 갔다왔어"])
def test_typed_answer(member: Member, make: Make, db: Session, answer: str):
    make(days=-1)
    found = _check(member)
    assert found and found["title"] == "어제 병원 다녀오셨나요?"
    member.say(found["conversation_id"], answer)
    [activity] = _rows(db, member, Activity)
    assert activity.occurred_on == today_kst() - timedelta(days=1)


def test_answer_with_details_is_linked(member: Member, make: Make, db: Session):
    occurrence_id = make(days=-1)
    member.say(_check(member)["conversation_id"], "병원에서 주사 맞았어")
    [activity] = _rows(db, member, Activity)
    row = db.get_one(ScheduleOccurrence, occurrence_id)
    assert (row.status, row.activity_id) == ("done", activity.id)
    assert activity.occurred_on == today_kst() - timedelta(days=1)


def test_waits_until_the_time(member: Member, make: Make, db: Session):
    make(start_time=time(15))
    pet = db.get_one(Pet, uuid.UUID(member.pet_id))
    user = db.get_one(User, pet.user_id)
    at = lambda hour: datetime.combine(today_kst(), time(hour), KST)  # noqa: E731
    before = check_in.find(db, user, pet, at(9))
    assert before and before.kind == "upcoming" and before.conversation_id is None
    assert before.title == "오늘 오후 3시에 병원 일정이 있어요"
    after = check_in.find(db, user, pet, at(16))
    assert after and after.kind == "ask"


def test_other_schedule_is_marked_done_without_activity(member: Member, make: Make, db: Session):
    occurrence_id = make("심장사상충 예방약", "medication")
    found = _check(member)
    assert found and found["title"] == "오늘 일정은 잘 마치셨나요?"
    _press(member, found, "네, 했어요")
    assert db.get_one(ScheduleOccurrence, occurrence_id).status == "done"
    assert _rows(db, member, Activity) == []


def test_nothing_to_ask(member: Member, make: Make, new_member: Callable[..., Member]):
    assert _check(member) is None
    make(kind="walk")
    make(days=1)
    make(days=-2)
    assert _check(member) is None
    member.say(member.talk(), "병원 다녀왔어")
    make()  # 먼저 다녀왔다고 말했다.
    assert _check(member) is None
    other = new_member()
    assert other.post(f"/pets/{member.pet_id}/check-in").status_code == 404
