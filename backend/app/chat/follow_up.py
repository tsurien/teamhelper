"""빈칸을 하나만 골라 이어서 묻는다. 어떤 칸을 물을지는 dialogue.py가 정한다."""

from collections.abc import Iterable
from datetime import datetime

from app.activities.models import Activity
from app.chat import cards
from app.chat.dialogue import LIVE, Asked, key_of, missing_slots, question_for
from app.chat.models import Conversation
from app.chat.schemas import Card
from app.core.schemas import Ref
from app.health.models import HealthNote
from app.schedules.models import Schedule


def ask_follow_up(
    conversation: Conversation,
    activities: Iterable[Activity],
    notes: Iterable[HealthNote] = (),
    schedules: Iterable[Schedule] = (),
    now: datetime | None = None,
) -> Card | None:
    """되묻는 중이거나 이미 물은 칸이면 묻지 않는다. 증상, 일정, 활동 순으로 하나만 묻는다."""
    if conversation.state != "idle":
        return None
    asked = Asked.read(conversation)
    if asked.question:
        return None
    for record in (*notes, *schedules, *activities):
        key = key_of(record)
        for slot in missing_slots(record):
            if slot in asked.slots.get(key, []):
                continue
            target, question = _ref(record), question_for(record, slot)
            asked.question = {
                "target": {"type": target.type, "id": str(target.id)},
                "field": slot,
                "question": question,
                "at": now.isoformat() if now else None,
            }
            asked.slots[key] = [*asked.slots.get(key, []), slot]
            asked.write(conversation)
            return cards.follow_up(target, question)
    return None


def open_question(conversation: Conversation, now: datetime) -> dict | None:
    """아직 살아 있는 질문. 30분이 지났으면 답을 기다리지 않는다."""
    question = Asked.read(conversation).question
    if question and (at := question.get("at")) and now - datetime.fromisoformat(at) > LIVE:
        return None
    return question


def _ref(record: Activity | HealthNote | Schedule) -> Ref:
    if isinstance(record, Schedule):
        return Ref(type="schedule", id=record.id, date=record.starts_on)
    if isinstance(record, HealthNote):
        return Ref(type="health_note", id=record.id, date=record.noted_on)
    return Ref(type="activity", id=record.id, date=record.occurred_on)
