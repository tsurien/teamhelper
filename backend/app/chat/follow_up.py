"""저장한 기록에 빠진 내용을 하나만 이어서 묻는다."""

import re
from collections.abc import Iterable

from app.activities.models import Activity
from app.chat import cards
from app.chat.models import Conversation
from app.chat.schemas import Card
from app.core.schemas import Ref
from app.health.models import HealthNote

_HOW_LONG = re.compile(r"\d+\s*(분|시간)|한\s*시간")
# 현관에서 달랬다는 말은 산책한 곳이 아니다.
_WHERE = re.compile(r"(?<!현관)(?<!문앞)(?<!문 앞)에서|공원|골목|동네|놀이터|바다|(?<![가-힣])산에")
_SINCE = re.compile(r"부터|처음|(\d+|며)\s*일째")


def _activity_question(activity: Activity) -> str | None:
    """이미 말한 내용은 다시 묻지 않는다."""
    if activity.activity_type == "walk":
        if not _HOW_LONG.search(activity.raw_text):
            return "산책은 얼마나 했어요?"
        return None if _WHERE.search(activity.raw_text) else "산책은 어디로 다녀왔어요?"
    if activity.description:
        return None
    return {"vet": "병원에서 무엇을 했어요?", "grooming": "어떤 미용을 했어요?"}.get(
        activity.activity_type
    )


def ask_follow_up(
    conversation: Conversation,
    activities: Iterable[Activity],
    notes: Iterable[HealthNote] = (),
) -> Card | None:
    """되묻는 중이거나 이미 물은 것이 있으면 묻지 않는다.

    증상은 언제부터였는지만 묻는다. 진단을 유도하는 질문은 넣지 않는다.
    """
    if conversation.state != "idle" or conversation.follow_up:
        return None
    for note in notes:
        if note.note_type == "symptom" and not _SINCE.search(note.content):
            target = Ref(type="health_note", id=note.id, date=note.noted_on)
            return _ask(conversation, target, "content", "언제부터 그랬어요?")
    for activity in activities:
        if question := _activity_question(activity):
            target = Ref(type="activity", id=activity.id, date=activity.occurred_on)
            return _ask(conversation, target, "description", question)
    return None


def _ask(conversation: Conversation, target: Ref, field: str, question: str) -> Card:
    conversation.follow_up = {
        "target": {"type": target.type, "id": str(target.id)},
        "field": field,
        "question": question,
    }
    return cards.follow_up(target, question)
