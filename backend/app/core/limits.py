"""한 사람이 AI를 너무 많이 부르지 못하게 센다. 서버 메모리에만 두므로 다시 켜면 처음부터 센다."""

import threading
import time
import uuid
from collections import deque

from app.core.errors import ApiError


class RateLimit:
    def __init__(self, *limits: tuple[float, int]) -> None:
        """limits는 (초, 횟수)를 짧은 시간부터 적는다."""
        self._limits = limits
        self._calls: dict[uuid.UUID, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, user_id: uuid.UUID) -> None:
        now = time.monotonic()
        with self._lock:
            calls = self._calls.setdefault(user_id, deque(maxlen=self._limits[-1][1]))
            for seconds, limit in self._limits:
                recent = [at for at in calls if now - at < seconds]
                if len(recent) >= limit:
                    wait = max(1, int(seconds - (now - recent[-limit])) + 1)
                    raise ApiError("too_many_requests", headers={"Retry-After": str(wait)})
            calls.append(now)

    def reset(self) -> None:
        with self._lock:
            self._calls.clear()
