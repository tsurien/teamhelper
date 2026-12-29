"""실시간 음성 인식용 임시 키 (API-027, 시스템 아키텍처 4.4).

브라우저는 이 키로 OpenAI에 직접 연결한다. 음성과 전사문은 서버를 거치지 않으며,
임시 키와 OpenAI API 키는 저장하거나 로그에 남기지 않는다.
"""

import hashlib
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any

import httpx

from app.chat.schemas import VoiceSession
from app.core.config import get_settings
from app.core.errors import ApiError

_URL = "https://api.openai.com/v1/realtime/client_secrets"
MODEL = "gpt-live-transcribe"
KEY_SECONDS = 60
_TIMEOUT = 10.0
_LIMITS = ((60.0, 3), (86400.0, 30))  # 1분에 3회, 하루 30회(잠정)

# 서버 메모리에만 두므로 다시 켜면 처음부터 센다.
_issued: dict[uuid.UUID, deque[float]] = {}
_lock = threading.Lock()


def _check_rate(user_id: uuid.UUID) -> None:
    now = time.monotonic()
    with _lock:
        calls = _issued.setdefault(user_id, deque(maxlen=_LIMITS[-1][1]))
        for seconds, limit in _LIMITS:
            recent = [at for at in calls if now - at < seconds]
            if len(recent) >= limit:
                wait = max(1, int(seconds - (now - recent[-limit])) + 1)
                raise ApiError("too_many_requests", headers={"Retry-After": str(wait)})
        calls.append(now)


def _request_body() -> dict[str, Any]:
    return {
        "expires_after": {"anchor": "created_at", "seconds": KEY_SECONDS},
        "session": {
            "type": "transcription",
            "audio": {
                "input": {
                    # 말이 끝나는 시점은 화면이 정해 commit한다. 이 모델은 서버 VAD를 쓰지 못한다.
                    "transcription": {"model": MODEL, "languages": ["ko"]},
                    "turn_detection": None,
                }
            },
        },
    }


def create_session(user_id: uuid.UUID) -> VoiceSession:
    api_key = get_settings().openai_api_key
    if api_key is None:
        raise ApiError("ai_unavailable")
    _check_rate(user_id)
    try:
        response = httpx.post(
            _URL,
            headers={
                "Authorization": f"Bearer {api_key.get_secret_value()}",
                # 회원 번호를 그대로 보내지 않고 되돌릴 수 없는 값으로 바꾼다.
                "OpenAI-Safety-Identifier": hashlib.sha256(user_id.bytes).hexdigest(),
            },
            json=_request_body(),
            timeout=_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
        return VoiceSession(
            client_secret=data["value"],
            expires_at=datetime.fromtimestamp(data["expires_at"], UTC),
            model=MODEL,
        )
    except httpx.TimeoutException:
        raise ApiError("ai_timeout") from None
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        raise ApiError("ai_unavailable") from None
