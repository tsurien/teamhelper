"""새 대화의 첫인사: 고르는 순서, 다시 묻지 않기, 떠나보낸 뒤."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.chat import tone
from app.core.clock import today_kst
from app.health.models import HealthNote
from app.pets.models import Pet
from app.schedules import service
from tests.conftest import Member


def _greet(member: Member, **params: Any) -> dict[str, Any]:
    response = member.get(f"/pets/{member.pet_id}/greeting", **params)
    assert response.status_code == 200, response.text
    return response.json()


def _pet(member: Member, db: Session) -> Pet:
    return db.get_one(Pet, uuid.UUID(member.pet_id))


def _note(member: Member, db: Session, content: str, days: int, kind: str = "symptom") -> None:
    pet = _pet(member, db)
    db.add(
        HealthNote(
            user_id=pet.user_id,
            pet_id=pet.id,
            created_by=pet.user_id,
            note_type=kind,
            content=content,
            noted_on=today_kst() - timedelta(days=days),
        )
    )
    db.commit()


def _walk(member: Member, db: Session, days: int = 1) -> None:
    member.say(member.talk(), "공원에서 30분 산책했어")
    db.query(Activity).filter(Activity.pet_id == uuid.UUID(member.pet_id)).update(
        {"occurred_on": today_kst() - timedelta(days=days)}
    )
    db.commit()


def test_without_records_it_only_says_hello(member: Member):
    found = _greet(member)
    assert found["key"] == "hello" and found["replies"] == []


def test_one_thing_is_said_in_order_and_not_repeated(member: Member, db: Session):
    pet = _pet(member, db)
    _walk(member, db)
    assert "어제 산책을 남겨 주셨어요" in _greet(member)["text"]
    _note(member, db, "기침을 두 번 했어\n그제부터", 2)
    symptom = _greet(member)
    assert "2일 전에 “기침을 두 번 했어”라고" in symptom["text"]
    _note(member, db, "심장사상충 약 먹임", 30, "medication")
    monthly = _greet(member)
    assert "심장사상충 약을 챙겼다고" in monthly["text"]
    service.create_schedule(
        db,
        pet,
        created_by=pet.user_id,
        title="정기 검진",
        schedule_type="vet",
        starts_on=today_kst() + timedelta(days=1),
        start_time=None,
        rrule=None,
        ends_on=None,
        source_message_id=None,
        now=datetime.now(UTC),
    )
    db.commit()
    first = _greet(member)
    assert "내일 ‘정기 검진’ 일정이 있어요" in first["text"]
    assert _greet(member, seen=[first["key"]])["key"] == monthly["key"]
    assert _greet(member, seen=[first["key"], monthly["key"]])["key"] == symptom["key"]


@pytest.mark.parametrize(
    ("content", "days", "kind"),
    [
        ("기침을 했어", 0, "symptom"),  # 방금 남긴 말을 되묻지 않는다.
        ("기침을 했어", 8, "symptom"),
        ("기침은 이제 괜찮아졌어", 1, "symptom"),
        ("심장사상충 약 먹임", 10, "medication"),
        ("심장사상충 약 먹임", 60, "medication"),
        ("처방약 먹임", 30, "medication"),
    ],
)
def test_it_does_not_ask(member: Member, db: Session, content: str, days: int, kind: str):
    _note(member, db, content, days, kind)
    assert _greet(member)["key"] == "hello"


def test_later_note_means_the_symptom_was_already_followed(member: Member, db: Session):
    _note(member, db, "기침을 했어", 3)
    _note(member, db, "잘 먹고 잘 놀았어", 1, "other")
    assert _greet(member)["key"] == "hello"


def test_buttons_send_words_that_are_understood(member: Member, db: Session):
    _note(member, db, "기침을 두 번 했어", 1)
    better, still = (reply["text"] for reply in _greet(member)["replies"])
    message = member.say(member.talk(), better)["assistant_message"]
    assert "다행이에요" in message["opening"]
    assert "follow_up" not in [card["kind"] for card in message["cards"]]
    message = member.say(member.talk(), still)["assistant_message"]
    assert "동물병원" in message["opening"]


def test_after_a_farewell_nothing_is_asked(member: Member, db: Session):
    _note(member, db, "기침을 했어", 1)
    member.say(member.talk(), "트러플이 무지개다리를 건넜어")
    found = _greet(member)
    assert found["key"] == "quiet" and "?" not in found["text"]
    response = member.post(f"/pets/{member.pet_id}/check-in")
    assert response.json()["check_in"] is None


def test_other_people_cannot_read_it(member: Member, browser: Any):
    assert browser().get(f"/pets/{member.pet_id}/greeting").status_code in (401, 403, 404)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("기침은 이제 괜찮아졌어", True),
        ("기침이 멈췄어", True),
        ("기침은 나았는데 오늘 토했어", False),
        ("기침이 안 나았어", False),
        ("기침을 했어", False),
    ],
)
def test_recovery_is_read_carefully(text: str, expected: bool):
    assert tone.is_recovered(text) is expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("트러플이 하늘나라로 갔어", True),
        ("우리 아이가 죽었어", True),
        ("친구 강아지가 무지개다리를 건넜대", False),
        ("화분이 죽었어", False),
    ],
)
def test_farewell_is_about_this_pet(text: str, expected: bool):
    assert tone.is_farewell_of(text, "트러플") is expected
