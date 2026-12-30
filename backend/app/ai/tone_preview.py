"""받아주는 말을 실제 OpenAI로 만들어 보고, 검사에 걸리는지까지 보여 준다. 아무것도 저장하지 않는다.

docker compose exec backend python -m app.ai.tone_preview
"""

import sys
import time

from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.openai_client import OpenAiClient
from app.ai.openai_services import OpenAiReplyWriter
from app.chat import warmth
from app.core.config import get_settings

SENTENCES: list[tuple[str, list[str]]] = [
    ("오늘 저녁에 40분 산책했어", []),
    ("산책은 한강공원으로 다녀왔어", ["오늘 저녁에 40분 산책했어"]),
    ("첫눈 와서 트러플 데리고 나갔어", []),
    ("비 오는데 우비 입고 산책했어", []),
    ("산책하다가 친구 강아지 만나서 한참 놀았어", []),
    ("미용하고 왔는데 너무 귀여워", []),
    ("현관에서 나 기다리고 있었어", []),
    ("내일 목욕시키려고", []),
    ("퇴근하고 너무 피곤했는데 그래도 산책 나갔어", []),
]


TALK = {"오늘 좀 힘들었어", "나 요즘 트러플 덕분에 산다", "심심하다", "오늘 환율 알려줘"}
SENTENCES += [(text, []) for text in sorted(TALK)]


def main() -> None:
    settings = get_settings()
    if settings.openai_api_key is None:
        sys.exit("OPENAI_API_KEY가 없습니다.")
    client = OpenAiClient(settings.openai_api_key.get_secret_value(), settings.ai_model)
    writer = OpenAiReplyWriter(client)
    for text, recent in SENTENCES:
        started = time.monotonic()
        try:
            line = (
                writer.write(
                    text,
                    [f"보호자: {said}" for said in recent],
                    "트러플",
                    saved=[] if text in TALK else ["기록을 저장했어요"],
                )
                or ""
            )
        except (AiTimeoutError, AiUnavailableError):
            line = ""
        spent = time.monotonic() - started
        mark = "사용" if warmth.is_safe(line, [text, *recent], is_talk=text in TALK) else "버림"
        print(f"{text}\n  [{mark}, {spent:.1f}초] {line or '(답 없음)'}")


if __name__ == "__main__":
    main()
