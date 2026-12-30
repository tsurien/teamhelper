"""그래프의 각 단계가 AI에게 묻는 말과 받는 형식. 규칙은 한 번에 뽑는 방식과 같은 조각을 쓴다."""

from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.ai import prompts
from app.ai.schemas import (
    ExtractedActivity,
    ExtractedHealthNote,
    ExtractedSchedule,
    ExtractedWeight,
    KnowledgeQuestion,
    SlotUpdate,
)
from app.core.schemas import SearchConditions


class Plan(BaseModel):
    branches: list[Literal["record", "schedule", "question", "search"]]
    others_pets: list[str]
    asks_medical_advice: bool
    answers_open_question: bool
    answer_date: date | None
    updates: list[SlotUpdate]
    removes: list[int]
    choices: list[int]
    confirms: bool | None


class Records(BaseModel):
    activities: list[ExtractedActivity]
    health_notes: list[ExtractedHealthNote]
    weight: ExtractedWeight | None


class Schedules(BaseModel):
    schedules: list[ExtractedSchedule]


class Question(BaseModel):
    question: KnowledgeQuestion | None
    more_eaten: list[str]


class Search(BaseModel):
    search: SearchConditions | None


CLASSIFY = f"""
You read one chat message from a Korean pet owner and decide which specialists must read it.
{prompts.COMMON}

branches - every specialist that is needed. Several can be needed for one message.
- record: something the registered pet already did, a symptom, medicine taken, a weight, or eating
  something dangerous. Also when it is not clear whose animal it is.
- schedule: something planned for the future or repeating (예약, 내일, 매달), or something the owner still
  has to do or book, even without a date (맡겨야 하는데). A finished event is record.
- question: asks whether a food is dangerous or about a named disease in general, or says that the pet
  ate or may have eaten something dangerous (then also record).
- search: wants to find old photos or posts.
- When unsure between including and leaving out a specialist, include it.
- Empty for a greeting, thanks, an unrelated message, something that did not happen, or a message that only
  answers open_question, only updates topics or only takes something back.
  But a weight told about a visit ("거기서 4.5kg 나왔대") is new: choose record.
{prompts.DIALOGUE}
{prompts.OWNERS}
Here you only fill others_pets. The specialists fill other_name.
{prompts.FLAGS}
""".strip()


def _specialist(job: str, *rules: str) -> str:
    return "\n".join(
        [
            f"You read one chat message from a Korean pet owner and extract only {job}.",
            prompts.COMMON,
            "Other parts of the message are handled by someone else. Ignore them.",
            "turns and topics are only for understanding. Topics are already saved: details, corrections and",
            "answers about them are handled by someone else, so do not extract them again. 또 or 다시 is new.",
            "If open_question is given and the message only answers it, return empty results.",
            "",
            *rules,
        ]
    )


BRANCHES: dict[str, tuple[str, type[BaseModel]]] = {
    "record": (
        _specialist(
            "what already happened",
            prompts.DATES,
            prompts.RECORDS,
            prompts.OWNERS,
            "If the pet ate or probably ate something dangerous, add a health_note of type other.",
        ),
        Records,
    ),
    "schedule": (
        _specialist("future plans", prompts.DATES, prompts.SCHEDULES, prompts.OWNERS),
        Schedules,
    ),
    "question": (
        _specialist("the food or disease question", prompts.OWNERS, prompts.QUESTION),
        Question,
    ),
    "search": (_specialist("the search conditions", prompts.DATES, prompts.SEARCH), Search),
}
