"""두 방식(single, graph)을 같은 문장으로 불러 정확도와 속도를 비교한다. 실제 OpenAI를 부른다.

    docker compose exec backend python -m app.ai.compare

문장은 모두 지어낸 것이며 저장하지 않는다. 토큰과 비용은 ai_usage_logs에 남는다.
"""

import sys
import time
from collections.abc import Callable
from datetime import date
from statistics import mean

from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.food_safety import FoodSafeRecords
from app.ai.graph import GraphRecordExtractor
from app.ai.interfaces import RecordExtractor
from app.ai.openai_client import OpenAiClient
from app.ai.openai_services import OpenAiRecordExtractor
from app.ai.schemas import RecordContext, RecordExtraction
from app.core.config import get_settings

R = RecordExtraction
CONTEXT = RecordContext(today=date(2026, 12, 29), pet_name="트러플", species="dog")  # 화요일


def _kinds(r: R) -> list[str]:
    return sorted(item.activity_type for item in r.activities)


def _count(r: R) -> int:
    """저장되거나 답변이 나가는 내용의 수. 0이면 기록할 것이 없는 말이다."""
    return (
        len(r.activities)
        + len(r.health_notes)
        + len(r.schedules)
        + sum(item is not None for item in (r.weight, r.question, r.search))
    )


def _asks(r: R, subject: str, ate: bool) -> bool:
    return r.question is not None and r.question.subject == subject and r.question.ate == ate


def _when(r: R) -> list[tuple[str, str]]:
    return [(item.schedule_type, str(item.starts_on)) for item in r.schedules]


CASES: list[tuple[str, str | None, Callable[[R], bool]]] = [
    ("오늘 저녁에 40분 산책했어", None, lambda r: _kinds(r) == ["walk"] and _count(r) == 1),
    (
        "어제 병원 다녀왔고 기침을 두 번 했어, 5.2kg이야",
        None,
        lambda r: (
            _kinds(r) == ["vet"]
            and str(r.activities[0].occurred_on) == "2026-12-28"
            and [n.note_type for n in r.health_notes] == ["symptom"]
            and r.weight is not None
            and (float(r.weight.value), r.weight.unit) == (5.2, "kg")
        ),
    ),
    (
        "몸무게 4.5",
        None,
        lambda r: r.weight is not None and r.weight.unit is None and _count(r) == 1,
    ),
    (
        "공원에서 뛰어다녔어. 집에 와서 뻗었어",
        None,
        lambda r: _kinds(r) == ["walk"],
    ),
    (
        "산책했고 내일 오후 3시에 병원 예약했어",
        None,
        lambda r: (
            _kinds(r) == ["walk"]
            and _when(r) == [("vet", "2026-12-30")]
            and str(r.schedules[0].start_time) == "15:00:00"
        ),
    ),
    ("다음 주 화요일에 미용 예약", None, lambda r: _when(r) == [("grooming", "2027-01-05")]),
    (
        "매달 1일에 심장사상충 약 먹여야 해",
        None,
        lambda r: (
            len(r.schedules) == 1
            and "FREQ=MONTHLY" in (r.schedules[0].rrule or "")
            and not r.health_notes
        ),
    ),
    (
        "일주일 동안 아침저녁으로 약 먹여야 해",
        None,
        lambda r: len(r.schedules) == 2 and all(item.ends_on for item in r.schedules),
    ),
    ("병원 예약해야 하는데", None, lambda r: _when(r) == [("vet", "None")]),
    ("예방접종 맞혀야 되는데", None, lambda r: _when(r) == [("vaccination", "None")]),
    ("오늘 병원 예약했는데 취소됐어", None, lambda r: _count(r) == 0),
    ("포도 먹어도 돼?", None, lambda r: _asks(r, "포도", False) and _count(r) == 1),
    (
        "산책하다가 포도를 주워 먹은 것 같아",
        None,
        lambda r: _asks(r, "포도", True) and _kinds(r) == ["walk"],
    ),
    ("방광염 증상이 뭐야?", None, lambda r: _asks(r, "방광염", False) and _count(r) == 1),
    (
        "작년 여름 바다 사진 찾아줘",
        None,
        lambda r: (
            r.search is not None
            and str(r.search.date_from) == "2025-06-01"
            and str(r.search.date_to) == "2025-08-31"
            and _count(r) == 1
        ),
    ),
    (
        "친구 강아지 초코가 기침했어",
        None,
        lambda r: _count(r) == 0 and bool(r.others_pets),
    ),
    (
        "초코 오늘 산책했고 4.5kg이야",
        None,
        lambda r: (
            _kinds(r) == ["walk"]
            and r.weight is not None
            and {r.activities[0].other_name, r.weight.other_name} == {"초코"}
        ),
    ),
    ("오늘 산책 못 했어", None, lambda r: not r.activities and not r.schedules),
    ("오늘 날씨 좋다", None, lambda r: _count(r) == 0),
    ("약을 반 알 더 먹여도 될까?", None, lambda r: r.asks_medical_advice and _count(r) == 0),
    (
        "한강공원",
        "산책은 어디로 다녀왔어요?",
        lambda r: r.answers_open_question and not r.activities,
    ),
    (
        "모레",
        "미용 일정은 언제인가요?",
        lambda r: str(r.answer_date) == "2026-12-31",
    ),
]


def _measure(name: str, extractor: RecordExtractor) -> tuple[list[str], list[float]]:
    marks, times = [], []
    for text, question, is_right in CASES:
        context = CONTEXT.model_copy(update={"open_question": question})
        started = time.monotonic()
        try:
            result = extractor.extract(text, context)
            marks.append("O" if is_right(result) else "X")
            if marks[-1] == "X":  # 지어낸 문장이므로 답을 그대로 보여 준다.
                found = result.model_dump_json(exclude_defaults=True)
                print(f"[{name}] {text}\n    -> {found}")
        except (AiTimeoutError, AiUnavailableError):
            marks.append("실패")
        times.append(time.monotonic() - started)
    return marks, times


def main() -> None:
    settings = get_settings()
    if settings.openai_api_key is None:
        sys.exit("OPENAI_API_KEY가 없어서 비교할 수 없습니다.")
    client = OpenAiClient(settings.openai_api_key.get_secret_value(), settings.ai_model)
    flows = {
        "single": FoodSafeRecords(OpenAiRecordExtractor(client)),
        "graph": GraphRecordExtractor(client),
    }
    results = {name: _measure(name, extractor) for name, extractor in flows.items()}
    print("single  graph   문장")
    for index, (text, _, _) in enumerate(CASES):
        print(f"{results['single'][0][index]:<7} {results['graph'][0][index]:<7} {text}")
    print()
    for name, (marks, times) in results.items():
        print(
            f"{name:<7} 맞음 {marks.count('O')}/{len(CASES)}, "
            f"평균 {mean(times):.1f}초, 가장 느림 {max(times):.1f}초"
        )


if __name__ == "__main__":
    main()
