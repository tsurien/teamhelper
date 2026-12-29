"""주간·월간 리포트 (API-102). 숫자는 서버가 기록에서 세고, AI는 그 숫자로 한마디만 쓴다.

- 산책 시간은 말한 산책만 더한다. 몇 번을 더했는지 함께 준다.
- 끝난 기간에만 AI를 부르고, 기록이 그대로면 다시 부르지 않는다.
- 증상, 병원, 투약, 떠나보낸 이야기는 AI에게 주지 않는다. 떠나보낸 아이의 리포트는 만들지 않는다.
"""

import hashlib
import json
import logging
import re
import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on, insert
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai import guard
from app.ai.errors import AiError
from app.ai.schemas import ReportFacts, ReportRecord
from app.chat import dialogue, greeting, tone, warmth
from app.core.clock import today_kst
from app.core.ids import uuid7
from app.core.jobs import JobContext, JobHandler, enqueue
from app.feed.models import FeedPost, Photo
from app.health.models import WeightMeasurement
from app.pets.models import Pet
from app.stats.models import StatsReport
from app.stats.schemas import ActivityCounts, Period, Report, ReportPhoto, ReportWeight
from app.stats.service import period_bounds

logger = logging.getLogger("crumbie.jobs")

JOB_TYPE = "stats_report_line"
_COUNTED = ("walk", "vet", "grooming")
_PHOTOS = 3
_RECORDS = 10
_RECORD_LENGTH = 80
_LINE_LENGTH = (10, 140)
# 서버가 세지 않은 비교와 평가
_WEEKDAYS = "월화수목금토일"
_DAYS = re.compile(rf"[{_WEEKDAYS}]요일")
_TIMES = {word: str(n) for n, word in enumerate("두 세 네 다섯 여섯 일곱 여덟 아홉 열".split(), 2)}
_SPELLED = re.compile(rf"(?<![가-힣])({'|'.join(_TIMES)})\s*번")
_COMPARES = re.compile(r"보다|늘었|늘어|줄었|줄어|평소|부족|충분|규칙적|꾸준")


def read(session: Session, pet: Pet, period: Period, day: date | None) -> Report | None:
    """기록이 없거나 떠나보낸 아이이면 None."""
    today = today_kst()
    start, end = period_bounds(period, day or today)
    if greeting.has_farewell(session, pet, datetime.now(UTC)):
        return None
    report = _count(session, pet, period, start, end)
    if report is None:
        return None
    report.is_finished = end < today
    if not report.is_finished:
        return report
    facts = _facts(session, pet, report)
    row = _row(session, pet, period, start)
    if row.facts_key != (key := _key(facts)):
        row.facts_key, row.line = key, None
        enqueue(session, JOB_TYPE, {"report_id": str(row.id)}, pet.user_id)
    report.is_writing = row.line is None
    report.line = row.line or report.line
    session.commit()
    return report


def claim(session: Session, pet: Pet, period: Period, start: date, end: date) -> Report | None:
    """처음 알릴 때만 리포트를 준다. 이미 알렸거나 보호자가 먼저 본 기간이면 None."""
    report = _count(session, pet, period, start, end)
    if report is None:
        return None
    created = session.scalar(
        insert(StatsReport)
        .values(id=uuid7(), pet_id=pet.id, period=period, start_date=start)
        .on_conflict_do_nothing(constraint="uq_stats_reports_period")
        .returning(StatsReport.id)
    )
    return report if created else None


def _row(session: Session, pet: Pet, period: Period, start: date) -> StatsReport:
    session.execute(
        insert(StatsReport)
        .values(id=uuid7(), pet_id=pet.id, period=period, start_date=start)
        .on_conflict_do_nothing(constraint="uq_stats_reports_period")
    )
    return session.scalars(
        select(StatsReport)
        .where(
            StatsReport.pet_id == pet.id,
            StatsReport.period == period,
            StatsReport.start_date == start,
        )
        .with_for_update()
    ).one()


# --- 세기 ---


def _count(session: Session, pet: Pet, period: Period, start: date, end: date) -> Report | None:
    rows = session.scalars(
        select(Activity)
        .where(
            Activity.pet_id == pet.id,
            Activity.occurred_on.between(start, end),
            Activity.activity_type.in_(_COUNTED),
        )
        .order_by(Activity.occurred_on, Activity.id)
    ).all()
    if not rows:
        return None
    counts = Counter(row.activity_type for row in rows)
    minutes: list[int] = []
    places: Counter[str] = Counter()
    for row in rows:
        if row.activity_type != "walk":
            continue
        length, place = dialogue.walk_details(row)
        if length:
            minutes.append(length)
        if place:
            places[place] += 1
    place, visits = places.most_common(1)[0] if places else (None, 0)
    report = Report(
        period=period,
        start_date=start,
        end_date=end,
        is_finished=False,
        counts=ActivityCounts(**{kind: counts[kind] for kind in _COUNTED}),
        walk_minutes=sum(minutes) or None,
        timed_walks=len(minutes),
        place=place,
        place_visits=visits,
        weight=_weight(session, pet, start, end),
        photos=_photos(session, pet, start, end),
        line="",
        is_writing=False,
    )
    report.line = fixed_line(report)
    return report


def _weight(session: Session, pet: Pet, start: date, end: date) -> ReportWeight | None:
    rows = session.scalars(
        select(WeightMeasurement)
        .where(WeightMeasurement.pet_id == pet.id, WeightMeasurement.measured_on <= end)
        .order_by(WeightMeasurement.measured_on.desc(), WeightMeasurement.id.desc())
        .limit(2)
    ).all()
    if not rows or rows[0].measured_on < start:
        return None
    return ReportWeight(
        weight_kg=rows[0].weight_kg, previous_kg=rows[1].weight_kg if len(rows) > 1 else None
    )


def _photos(session: Session, pet: Pet, start: date, end: date) -> list[ReportPhoto]:
    """게시물마다 첫 사진을 하나씩, 기간에 고르게 고른다."""
    rows = session.execute(
        select(Photo.id, FeedPost.id)
        .join(FeedPost, FeedPost.id == Photo.post_id)
        .where(FeedPost.pet_id == pet.id, FeedPost.activity_date.between(start, end))
        .ext(distinct_on(FeedPost.activity_date, FeedPost.id))
        .order_by(FeedPost.activity_date, FeedPost.id, Photo.position)
    ).all()
    return [
        ReportPhoto(
            post_id=post_id,
            thumbnail_url=f"/api/v1/pets/{pet.id}/photos/{photo_id}/image?size=thumbnail",
        )
        for photo_id, post_id in _spread(rows, _PHOTOS)
    ]


def _spread[T](rows: Sequence[T], limit: int) -> list[T]:
    if len(rows) <= limit:
        return list(rows)
    return [rows[index * (len(rows) - 1) // (limit - 1)] for index in range(limit)]


# --- 한마디 ---


def fixed_line(report: Report) -> str:
    """AI를 쓰지 않을 때의 문장."""
    span = "한 주예요" if report.period == "week" else "한 달이에요"
    if report.counts.walk:
        return f"산책 {report.counts.walk}번이 차곡차곡 쌓인 {span}."
    if report.counts.vet:
        return f"병원에 다녀온 {span}. 보호자도 고생 많으셨어요."
    return f"미용으로 새 단장을 한 {span}."


def _facts(session: Session, pet: Pet, report: Report) -> ReportFacts:
    """AI에게 줄 자료. 병원 다녀온 글과 아픈 이야기는 뺀다."""
    contents = session.execute(
        select(FeedPost.content, FeedPost.activity_date)
        .outerjoin(Activity, Activity.id == FeedPost.activity_id)
        .where(
            FeedPost.pet_id == pet.id,
            FeedPost.activity_date.between(report.start_date, report.end_date),
            func.coalesce(Activity.activity_type, "other") != "vet",
            FeedPost.content.is_not(None),
        )
        .order_by(FeedPost.activity_date, FeedPost.id)
    ).all()
    told = [
        ReportRecord(
            day=_day_name(report.period, day), text=" ".join(content.split())[:_RECORD_LENGTH]
        )
        for content, day in contents
        if content.strip()
        and "병원" not in content
        and not tone.sounds_hurt(content)
        and not guard.is_attack(content)
    ]
    return ReportFacts(
        period=report.period,
        pet_name=pet.name,
        walks=report.counts.walk,
        walk_minutes=report.walk_minutes,
        place=report.place,
        groomings=report.counts.grooming,
        records=_spread(told, _RECORDS),
        previous=_previous_line(session, pet, report),
    )


def _day_name(period: Period, day: date) -> str:
    return f"{_WEEKDAYS[day.weekday()]}요일" if period == "week" else day.isoformat()


def _previous_line(session: Session, pet: Pet, report: Report) -> str | None:
    return session.scalar(
        select(StatsReport.line)
        .where(
            StatsReport.pet_id == pet.id,
            StatsReport.period == report.period,
            StatsReport.start_date < report.start_date,
            StatsReport.line != "",
        )
        .order_by(StatsReport.start_date.desc())
        .limit(1)
    )


def _key(facts: ReportFacts) -> str:
    return hashlib.sha256(facts.model_dump_json(exclude={"previous"}).encode()).hexdigest()


def is_safe_line(line: str, facts: ReportFacts) -> bool:
    """기록에 있는 숫자·장소·요일만 말하고, 지난번 문장을 그대로 되풀이하지 않는다."""
    texts = [record.text for record in facts.records]
    numbers = facts.model_dump(mode="json", exclude={"records", "previous"})
    known = json.dumps([numbers, texts], ensure_ascii=False)
    days = {record.day for record in facts.records}
    if line == facts.previous or not set(_DAYS.findall(line)) <= days | set(_DAYS.findall(known)):
        return False
    counts = {str(facts.walks), str(facts.groomings), *re.findall(r"(\d+)\s*번", " ".join(texts))}
    if any(
        _TIMES[word] not in counts and f"{word} 번" not in known for word in _SPELLED.findall(line)
    ):
        return False
    if not _LINE_LENGTH[0] <= len(line) <= _LINE_LENGTH[1] or "?" in line:
        return False
    return not _COMPARES.search(line) and warmth.is_grounded(line, known)


def _write(session: Session, payload: dict[str, Any], context: JobContext) -> None:
    row = session.get(StatsReport, uuid.UUID(payload["report_id"]))
    if row is None or row.line is not None:
        return
    pet = session.get_one(Pet, row.pet_id)
    period: Period = "week" if row.period == "week" else "month"
    report = _count(session, pet, period, *period_bounds(period, row.start_date))
    facts = _facts(session, pet, report) if report else None
    if facts is None or _key(facts) != row.facts_key:
        row.facts_key = None  # 그사이 기록이 바뀌었다. 다음에 볼 때 다시 쓴다.
        return
    line = ""
    if facts.records or facts.walks:
        try:
            line = " ".join((context.ai.report_writer.write(facts) or "").split())
        except AiError as error:
            logger.warning("report line falls back: %s", type(error).__name__)
    row.line = line if line and is_safe_line(line, facts) else ""


def _give_up(session: Session, payload: dict[str, Any]) -> None:
    if row := session.get(StatsReport, uuid.UUID(payload["report_id"])):
        row.line = row.line or ""


REPORT_LINE = JobHandler(run=_write, give_up=_give_up)


# --- 알림 ---

_NOTIFY_DAYS = 3  # 서버가 꺼져 있었으면 사흘 안에는 늦게라도 알린다.


def due_periods(day: date) -> list[tuple[Period, date, date]]:
    """이날 알릴 수 있는, 막 끝난 주와 달."""
    found: list[tuple[Period, date, date]] = []
    for period in ("week", "month"):
        this_start, _ = period_bounds(period, day)
        if (day - this_start).days < _NOTIFY_DAYS:
            found.append((period, *period_bounds(period, this_start - timedelta(days=1))))
    return found
