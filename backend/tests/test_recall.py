"""앞에서 말한 것을 기억해 대화를 잇는지 본다."""

import uuid
from dataclasses import replace
from datetime import time, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.fakes import fake_ai_services
from app.ai.provider import get_ai_services
from app.ai.schemas import ExtractedActivity, ExtractedSchedule, RecordContext, RecordExtraction
from app.chat import recall
from app.main import app
from app.schedules.models import Schedule
from tests.conftest import Member


def _walks(db: Session, member: Member) -> list[Activity]:
    db.expire_all()
    db.rollback()
    return list(
        db.scalars(
            select(Activity)
            .where(Activity.pet_id == uuid.UUID(member.pet_id))
            .order_by(Activity.id)
        )
    )


def _titles(reply: dict) -> list[str]:
    return [card["title"] for card in reply["assistant_message"]["cards"]]


class _WalkAndVet:
    def extract(self, text: str, context: RecordContext) -> RecordExtraction:
        return RecordExtraction(
            activities=[ExtractedActivity(activity_type="walk", title="산책")],
            schedules=[
                ExtractedSchedule(
                    title="병원 방문",
                    schedule_type="vet",
                    starts_on=context.today + timedelta(days=1),
                    start_time=time(15),
                )
            ],
        )


def test_the_same_walk_is_not_saved_or_asked_twice(member: Member, db: Session):
    talk = member.talk()
    member.say(talk, "공원에서 40분 산책했어")
    services = replace(fake_ai_services(), record_extractor=_WalkAndVet())
    app.dependency_overrides[get_ai_services] = lambda: services
    try:
        reply = member.say(talk, "산책했고 내일 오후 3시에 병원 예약했어")
    finally:
        app.dependency_overrides.pop(get_ai_services)
    assert "네, 아까 들려주신 산책이죠! 잘 남겨 뒀어요" in _titles(reply)
    assert any("일정을 저장했어요" in title for title in _titles(reply))
    assert "follow_up" not in [card["kind"] for card in reply["assistant_message"]["cards"]]
    assert len(_walks(db, member)) == 1


def test_new_detail_is_added_to_the_same_walk(member: Member, db: Session):
    talk = member.talk()
    member.say(talk, "40분 산책했어")
    reply = member.say(talk, "아 한강공원에서 산책했어")
    assert _titles(reply)[0] == "산책 기록에 내용을 더했어요"
    [walk] = _walks(db, member)
    assert "한강공원" in walk.description


@pytest.mark.parametrize("text", ["또 산책했어", "공원에서 20분 산책했어", "바다에서 산책했어"])
def test_another_walk_is_saved(member: Member, db: Session, text: str):
    talk = member.talk()
    member.say(talk, "공원에서 40분 산책했어")
    member.say(talk, text)
    assert len(_walks(db, member)) == 2


def test_other_conversation_is_not_mixed(member: Member, db: Session):
    member.say(member.talk(), "공원에서 40분 산책했어")
    member.say(member.talk(), "산책했어")
    assert len(_walks(db, member)) == 2


def test_complaint_is_answered_but_never_written_down(member: Member, db: Session):
    talk = member.talk()
    member.say(talk, "산책했어")
    reply = member.say(talk, "좀전에 40분 했다고 했잖아")
    assert "죄송해요" in reply["assistant_message"]["opening"]
    [walk] = _walks(db, member)
    assert walk.description == "시간: 40분"
    member.say(talk, "또 산책했어")
    reply = member.say(talk, "아까 말했잖아")
    assert "죄송해요" in reply["assistant_message"]["opening"]
    assert [row.description for row in _walks(db, member)] == ["시간: 40분", None]


@pytest.mark.parametrize(
    ("text", "answer"),
    [
        ("좀전에 40분 했다고 했잖아", "40분"),
        ("아까 한강공원이라고 했잖아", "한강공원"),
        ("어제부터라고 말했잖아", "어제부터"),
        ("아까 말했잖아", None),
        ("왜 자꾸 물어봐", None),
    ],
)
def test_only_the_answer_is_kept(text: str, answer: str | None):
    assert recall.is_complaint(text)
    assert recall.answer_in(text) == answer


@pytest.mark.parametrize(
    "text", ["40분 정도 했어", "한강공원", "아까 산책했어", "방금 병원 다녀왔어"]
)
def test_plain_answers_are_not_complaints(text: str):
    assert not recall.is_complaint(text)


def test_the_same_schedule_is_not_saved_twice(member: Member, db: Session):
    talk = member.talk()
    member.say(talk, "내일 오후 3시에 병원 예약")
    reply = member.say(talk, "내일 오후 3시에 병원 예약")
    assert "이미 챙겨 뒀어요" in _titles(reply)[0]
    member.say(talk, "내일 오후 5시에 병원 예약")
    rows = db.scalars(select(Schedule).where(Schedule.pet_id == uuid.UUID(member.pet_id))).all()
    assert len(rows) == 2
