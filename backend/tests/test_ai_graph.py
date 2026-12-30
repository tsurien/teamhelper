"""LangGraph 흐름: 필요한 갈래만 부르기, 합치기, 실패, 위험 음식. 실제 OpenAI는 부르지 않는다."""

import threading
from dataclasses import replace
from datetime import date
from typing import Any

import langsmith.utils
import pytest

from app.ai.compare import CASES
from app.ai.errors import AiFormatError, AiTimeoutError, AiUnavailableError
from app.ai.fakes import fake_ai_services
from app.ai.graph import GraphRecordExtractor
from app.ai.provider import get_ai_services
from app.ai.schemas import RecordContext
from app.main import app
from tests.conftest import Member

CONTEXT = RecordContext(today=date(2026, 12, 29), pet_name="트러플", species="dog")
WALK = {"activity_type": "walk", "title": "산책"}
RECORD = {"activities": [WALK], "health_notes": [], "weight": None}
SCHEDULE = {"schedules": [{"title": "병원", "schedule_type": "vet", "starts_on": "2026-12-30"}]}


class Script:
    """단계마다 정해 둔 답을 준다."""

    def __init__(self, branches: list[str], **answers: Any) -> None:
        plan = {
            "branches": branches,
            "others_pets": [],
            "asks_medical_advice": False,
            "answers_open_question": False,
            "answer_date": None,
            "updates": [],
            "confirms": None,
            "removes": [],
            "choices": [],
        }
        self._answers = {"classify": plan | answers.pop("plan", {})} | answers
        self.calls: list[str] = []
        self.traced: list[Any] = []

    def ask(self, purpose: str, instructions: str, content: list[dict[str, str]], answer: Any):
        name = purpose.removeprefix("graph_")
        self.calls.append(name)
        self.traced.append(langsmith.utils.tracing_is_enabled())
        found = self._answers[name]
        if isinstance(found, Exception):
            raise found
        return answer.model_validate(found() if callable(found) else found)


def test_only_needed_branches_run_and_are_merged():
    script = Script(["record", "schedule"], record=RECORD, schedule=SCHEDULE)
    result = GraphRecordExtractor(script).extract("산책했고 내일 병원 예약했어", CONTEXT)
    assert script.calls[0] == "classify" and sorted(script.calls[1:]) == ["record", "schedule"]
    assert [item.title for item in result.activities] == ["산책"]
    assert result.schedules[0].starts_on == date(2026, 12, 30)
    assert result.question is None and result.search is None


def test_branches_run_at_the_same_time():
    meet = threading.Barrier(2, timeout=5)  # 차례로 돌면 시간이 지나 실패한다.

    def wait(value: dict[str, Any]):
        return lambda: (meet.wait(), value)[1]

    script = Script(["record", "schedule"], record=wait(RECORD), schedule=wait(SCHEDULE))
    result = GraphRecordExtractor(script).extract("산책했고 내일 병원", CONTEXT)
    assert result.activities and result.schedules


def test_message_without_records_asks_only_once():
    script = Script([], plan={"answers_open_question": True, "others_pets": ["초코"]})
    result = GraphRecordExtractor(script).extract("한강공원", CONTEXT)
    assert script.calls == ["classify"]
    assert result.answers_open_question and result.others_pets == ["초코"]
    assert result.activities == []


@pytest.mark.parametrize("error", [AiTimeoutError(), AiUnavailableError("http error")])
@pytest.mark.parametrize("step", ["classify", "schedule"])
def test_one_failure_saves_nothing(error: Exception, step: str):
    script = Script(["record", "schedule"], **{"record": RECORD, "schedule": SCHEDULE, step: error})
    with pytest.raises(type(error)):
        GraphRecordExtractor(script).extract("산책했고 내일 병원", CONTEXT)


@pytest.mark.parametrize(
    "script",
    [
        Script(["record"], record=RECORD),  # AI가 포도를 놓쳤다.
        Script(["record"], record=AiTimeoutError()),
        Script([], classify=AiUnavailableError("http error")),
    ],
)
def test_eaten_danger_is_always_warned(script: Script):
    result = GraphRecordExtractor(script).extract("트러플이 포도를 먹었어", CONTEXT)
    assert result.question is not None
    assert (result.question.subject, result.question.ate) == ("포도", True)


def test_text_is_never_traced(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    langsmith.utils.get_env_var.cache_clear()
    script = Script(["record"], record=RECORD)
    GraphRecordExtractor(script).extract("산책했어", CONTEXT)
    monkeypatch.undo()
    langsmith.utils.get_env_var.cache_clear()
    assert script.traced == [False, False]


def test_comparison_sentences_are_unique():
    assert len({text for text, _, _ in CASES}) == len(CASES) == 22


def test_chat_saves_what_the_graph_found(member: Member):
    script = Script(["record"], record=RECORD)
    services = replace(fake_ai_services(), record_extractor=GraphRecordExtractor(script))
    app.dependency_overrides[get_ai_services] = lambda: services
    try:
        reply = member.say(member.talk(), "산책했어")
    finally:
        app.dependency_overrides.pop(get_ai_services)
    assert script.calls == ["classify", "record"]
    assert reply["assistant_message"]["cards"][0]["title"] == "산책 기록을 저장했어요"


def test_a_word_in_the_weight_loses_only_the_weight():
    """실제 AI가 몸무게 칸에 숫자가 아닌 말을 써서 답 전체를 잃은 적이 있다 (2026-12-30)."""
    record = RECORD | {"weight": {"value": "모름", "unit": None}}
    result = GraphRecordExtractor(Script(["record"], record=record)).extract("산책했어", CONTEXT)
    assert result.weight is None and len(result.activities) == 1
    record = RECORD | {"weight": {"value": "4.5kg", "unit": None}}
    result = GraphRecordExtractor(Script(["record"], record=record)).extract("4.5kg", CONTEXT)
    assert (str(result.weight.value), result.weight.unit) == ("4.5", "kg")


def test_wrongly_formatted_answer_is_asked_once_more():
    answers = [AiFormatError("ValidationError"), RECORD]

    class Again(Script):
        def ask(self, purpose: str, *args: Any):
            if purpose == "graph_record":
                self._answers["record"] = answers.pop(0)
            return super().ask(purpose, *args)

    script = Again(["record"])
    assert GraphRecordExtractor(script).extract("산책했어", CONTEXT).activities
    assert script.calls == ["classify", "record", "record"]
    answers[:] = [AiFormatError("a"), AiFormatError("b")]
    with pytest.raises(AiUnavailableError):
        GraphRecordExtractor(Again(["record"])).extract("산책했어", CONTEXT)
