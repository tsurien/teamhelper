"""OpenAI Python SDK로 Responses API를 부른다. 정해 둔 JSON 형식으로만 답을 받는다(Structured Outputs).

- 요청과 응답의 내용은 로그에 남기지 않는다. ai_usage_logs에는 토큰, 비용, 시간만 적는다.
- store를 꺼서 OpenAI의 응답 저장 기능을 쓰지 않는다. 악용 감시용 보관은 별개이다.
"""

import base64
import logging
import time
from decimal import Decimal
from typing import Any, TypeVar

from openai import APIStatusError, APITimeoutError, OpenAI, OpenAIError
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.ai import guard
from app.ai.errors import AiFormatError, AiTimeoutError, AiUnavailableError
from app.core.db import get_engine
from app.core.models import AiUsageLog

logger = logging.getLogger("crumbie.ai")
T = TypeVar("T", bound=BaseModel)

# 100만 토큰당 달러 (입력, 출력). 2026-12-21 OpenAI 가격표 기준이며 사용 기록의 추정값에만 쓴다.
_PRICES = {"gpt-6-luna": (Decimal("0.10"), Decimal("0.50"))}
# 모델에 보내는 형식에서 빼는 값. 길이와 범위는 답을 받은 뒤 다시 검사한다.
_DROPPED = {
    "default",
    "title",
    "format",
    "pattern",
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "minimum",
    "maximum",
    "exclusiveMinimum",
}


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """모든 필드를 필수로 만들고 정의하지 않은 필드를 막는다(strict 모드 조건)."""

    def clean(node: Any) -> Any:
        if isinstance(node, list):
            return [clean(item) for item in node]
        if not isinstance(node, dict):
            return node
        result = {}
        for name, value in node.items():
            if name in ("properties", "$defs"):
                result[name] = {key: clean(item) for key, item in value.items()}
            elif name not in _DROPPED:
                result[name] = clean(value)
        if "properties" in result:
            result["required"] = list(result["properties"])
            result["additionalProperties"] = False
        return result

    return clean(model.model_json_schema())


def image_part(image: bytes, mime_type: str) -> dict[str, str]:
    data = base64.b64encode(image).decode()
    return {"type": "input_image", "image_url": f"data:{mime_type};base64,{data}"}


def text_part(text: str) -> dict[str, str]:
    return {"type": "input_text", "text": text}


class OpenAiClient:
    def __init__(
        self, api_key: str, model: str, timeout: float = 25.0, sdk: OpenAI | None = None
    ) -> None:
        # 다시 부르기는 화면의 "다시 보내기"에 맡긴다. 여기서 되풀이하면 답이 끝없이 늦어진다.
        self._sdk = sdk or OpenAI(api_key=api_key, timeout=timeout, max_retries=0)
        self._model = model

    def ask(
        self,
        purpose: str,
        instructions: str,
        content: list[dict[str, str]],
        answer: type[T],
        *,
        effort: str = "low",
        timeout: float | None = None,
    ) -> T:
        """timeout은 늦으면 없는 셈 치는 일에만 짧게 준다."""
        # 부르는 쪽이 빠뜨려도 개인정보가 나가지 않게 여기서 한 번 더 가린다.
        content = [
            {**part, "text": guard.mask(part["text"])} if part["type"] == "input_text" else part
            for part in content
        ]
        body = {
            "model": self._model,
            "instructions": instructions,
            "input": [{"role": "user", "content": content}],
            "reasoning": {"effort": effort},
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": answer.__name__,
                    "schema": strict_schema(answer),
                    "strict": True,
                }
            },
        }
        started, status, data = time.monotonic(), "failed", {}
        try:
            options = {"timeout": timeout} if timeout else {}
            response = self._sdk.responses.create(**body, **options)
            data = response.model_dump(mode="json", warnings=False)
            output = _output_text(data)
            sent = " ".join(part.get("text", "") for part in content)
            if guard.leaks(instructions, output, sent):
                raise ValueError("instructions in output")
            result = answer.model_validate_json(output)
            status = "success"
            return result
        except APITimeoutError:
            status = "timeout"
            raise AiTimeoutError from None
        except APIStatusError as error:
            # 키나 사용 한도 문제를 찾을 수 있게 상태 번호만 남긴다.
            logger.error("openai %s failed: http %s", purpose, error.status_code)
            raise AiUnavailableError("http error") from None
        except ValidationError as error:
            logger.error("openai %s failed: %s", purpose, _reason(error))
            raise AiFormatError(type(error).__name__) from None
        except (OpenAIError, ValueError, KeyError, TypeError) as error:
            logger.error("openai %s failed: %s", purpose, _reason(error))
            raise AiUnavailableError(type(error).__name__) from None
        finally:
            self._log_usage(purpose, status, data, int((time.monotonic() - started) * 1000))

    def _log_usage(self, purpose: str, status: str, data: dict[str, Any], latency: int) -> None:
        """기록에 실패해도 보호자의 요청은 계속한다."""
        usage = data.get("usage") or {}
        tokens_in, tokens_out = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        price = _PRICES.get(self._model)
        cost = (tokens_in * price[0] + tokens_out * price[1]) / 1_000_000 if price else None
        try:
            with Session(get_engine()) as session:
                session.add(
                    AiUsageLog(
                        purpose=purpose,
                        provider="openai",
                        model=self._model,
                        status=status,
                        input_tokens=tokens_in,
                        output_tokens=tokens_out,
                        latency_ms=latency,
                        estimated_cost_usd=cost,
                        request_id=data.get("id"),
                    )
                )
                session.commit()
        except Exception as error:
            logger.warning("ai usage was not saved: %s", type(error).__name__)


def _reason(error: Exception) -> str:
    """형식이 틀렸으면 어느 칸인지까지 적는다. AI가 쓴 값은 적지 않는다."""
    if not isinstance(error, ValidationError):
        return type(error).__name__
    rows = error.errors(include_input=False, include_context=False, include_url=False)
    places = {f"{'.'.join(map(str, row['loc']))}({row['type']})" for row in rows}
    return f"ValidationError {', '.join(sorted(places))}"


def _output_text(data: dict[str, Any]) -> str:
    """거절했거나 답이 잘렸으면 ValueError."""
    if data.get("status") != "completed":
        raise ValueError("incomplete response")
    for item in data["output"]:
        if item.get("type") != "message":
            continue
        for part in item["content"]:
            if part.get("type") == "output_text":
                return part["text"]
    raise ValueError("no text in response")
