"""리포트 한마디를 실제 OpenAI로 써 보고, 검사에 걸리는지까지 보여 준다. 아무것도 저장하지 않는다.

docker compose exec backend python -m app.ai.report_preview
"""

import sys

from app.ai.errors import AiError
from app.ai.openai_client import OpenAiClient
from app.ai.openai_services import OpenAiReportWriter
from app.ai.schemas import ReportFacts, ReportRecord
from app.core.config import get_settings
from app.stats import report


def _facts(
    period: str, walks: int, minutes: int | None, place: str | None, *records: tuple[str, str]
) -> ReportFacts:
    return ReportFacts(
        period=period,
        pet_name="트러플",
        walks=walks,
        walk_minutes=minutes,
        place=place,
        groomings=0,
        records=[ReportRecord(day=day, text=text) for day, text in records],
    )


CASES = [
    (
        "이야기가 있는 주",
        _facts(
            "week",
            4,
            160,
            "보라매공원",
            ("월요일", "보라매공원에서 40분 산책했어"),
            ("목요일", "낙엽 냄새 맡느라 한참 안 움직였어"),
            ("금요일", "현관에서 나 기다리고 있었어"),
        ),
    ),
    (
        "산책만 한 주",
        _facts("week", 2, 70, None, ("화요일", "산책했어"), ("화요일", "저녁에도 또 산책했어")),
    ),
    ("글이 없는 주", _facts("week", 3, None, "한강공원")),
    (
        "한 달",
        _facts(
            "month",
            13,
            430,
            "보라매공원",
            ("2026-12-05", "눈 오는 날 집 앞 공원에서 30분쯤 산책했어"),
            ("2026-12-14", "거실에서 공놀이했어"),
            ("2026-12-22", "목욕하고 이불 속에서 잠들었어"),
        ),
    ),
]


def main() -> None:
    settings = get_settings()
    if settings.openai_api_key is None:
        sys.exit("OPENAI_API_KEY가 없습니다.")
    client = OpenAiClient(settings.openai_api_key.get_secret_value(), settings.ai_model)
    writer = OpenAiReportWriter(client)
    previous = None  # 앞 문장을 넘겨 표현이 겹치지 않는지 본다.
    for name, facts in CASES:
        facts.previous = previous
        try:
            line = writer.write(facts) or ""
        except AiError as error:
            line = ""
            print(f"  실패: {type(error).__name__}")
        previous = line or previous
        mark = "사용" if report.is_safe_line(line, facts) else "버림"
        print(f"■ {name}\n  [{mark}] {line or '(답 없음)'}")


if __name__ == "__main__":
    main()
