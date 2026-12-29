"""활동 통계 응답 모델 (API 설계서 6.28, 6.36, 6.37)."""

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.core.schemas import WeightKg

Period = Literal["week", "month"]


class ActivityCounts(BaseModel):
    """활동 횟수 (6.28)"""

    walk: int
    vet: int
    grooming: int


class TrendPoint(BaseModel):
    """주별 산책 횟수 (6.36). 그 주에 활동 기록이 없으면 count는 null이다."""

    week_start: date
    count: int | None


class Stats(BaseModel):
    """활동 통계 (6.37). 기록이 없으면 counts는 0이 아니라 null이다."""

    period: Period
    start_date: date
    end_date: date
    has_records: bool
    counts: ActivityCounts | None
    days_without_records: int
    walk_trend: list[TrendPoint]


class ReportWeight(BaseModel):
    """기간 안에서 마지막으로 잰 몸무게와 그 앞의 몸무게"""

    weight_kg: WeightKg
    previous_kg: WeightKg | None


class ReportPhoto(BaseModel):
    post_id: uuid.UUID
    thumbnail_url: str


class Report(BaseModel):
    """주간·월간 리포트. 와이낫에서 더했다."""

    period: Period
    start_date: date
    end_date: date
    is_finished: bool
    counts: ActivityCounts
    walk_minutes: int | None  # 시간을 말한 산책만 더한 값
    timed_walks: int  # 시간을 말한 산책 수
    place: str | None  # 가장 많이 간 곳
    place_visits: int
    weight: ReportWeight | None
    photos: list[ReportPhoto]
    line: str
    is_writing: bool  # AI가 한마디를 쓰는 중. 그동안 정해진 문장을 준다.
