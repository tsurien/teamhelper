"""다음 페이지 위치(cursor) 만들기와 읽기 (API 설계서 2.6). 화면은 값을 그대로 돌려준다."""

import base64
import binascii
import json
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from app.core.errors import ApiError, ErrorDetail


def encode_cursor(sort_value: str, row_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(json.dumps([sort_value, str(row_id)]).encode()).decode()


def decode_cursor[T](cursor: str, parse: Callable[[str], T]) -> tuple[T, uuid.UUID]:
    try:
        value: Any = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        sort_value, row_id = value
        return parse(sort_value), uuid.UUID(row_id)
    except (binascii.Error, ValueError, TypeError, AttributeError) as exc:
        detail = ErrorDetail(field="cursor", reason="형식이 올바르지 않아요.")
        raise ApiError("validation_error", details=[detail]) from exc


def split_page[R](
    rows: Sequence[R], limit: int, position: Callable[[R], tuple[str, uuid.UUID]]
) -> tuple[Sequence[R], str | None]:
    """limit보다 1개 더 읽은 결과를 이번 페이지와 다음 위치로 나눈다."""
    shown = rows[:limit]
    return shown, encode_cursor(*position(shown[-1])) if len(rows) > limit else None
