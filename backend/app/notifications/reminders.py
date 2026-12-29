"""오전 6시(한국 시각)에 하루 한 번 받은 알림을 만든다 (알림 정책 1장, 4장, 5장).

앱 알림에는 일정 제목을 그대로 보여준다. 메일에 쓸 문구는 emails.py에서 따로 만든다.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Engine, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.auth.models import NotificationSettings, User
from app.chat import greeting
from app.core.clock import KST
from app.core.ids import uuid7
from app.core.jobs import JobContext, JobHandler, enqueue
from app.core.models import Job
from app.notifications.models import Notification, OutboundEmail
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence
from app.schedules.recurrence import clamp_day
from app.schedules.service import REMIND_TIME, extend_recurring, recurrence_text
from app.stats import report

JOB_TYPE = "daily_notifications"
_INACTIVE_DAYS = 7
REPORT_KEY = "report:"
_LOCK_KEY = 6_102_026  # 서버가 여러 개여도 하루 작업을 한 번만 넣게 하는 잠금


def enqueue_daily(engine: Engine, now: datetime | None = None) -> None:
    """오전 6시가 지났고 오늘 작업이 없으면 넣는다. 서버가 늦게 켜져도 그날 안에는 보낸다."""
    local = (now or datetime.now(UTC)).astimezone(KST)
    if local.time() < REMIND_TIME:
        return
    day = local.date().isoformat()
    with Session(engine) as session:
        session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))
        done = session.scalar(
            select(Job.id).where(Job.job_type == JOB_TYPE, Job.payload["date"].astext == day)
        )
        if done is None:
            enqueue(session, JOB_TYPE, {"date": day})
        session.commit()


def _run(session: Session, payload: dict[str, Any], context: JobContext) -> None:
    day = date.fromisoformat(payload["date"])
    # 메일을 받을 수 있는 회원. 나머지는 앱 알림만 보내며 실패가 아니다.
    mailable = set(
        session.scalars(
            select(NotificationSettings.user_id).where(
                NotificationSettings.email_enabled,
                NotificationSettings.email_verified_at.is_not(None),
            )
        )
    )
    _schedules(session, day, mailable)
    _anniversaries(session, day, mailable)
    _inactive(session, day, mailable)
    _reports(session, day)
    extend_recurring(session, datetime.now(UTC))


DAILY_NOTIFICATIONS = JobHandler(run=_run)


def _at_six(day: date) -> datetime:
    return datetime.combine(day, REMIND_TIME, KST)


def _add(session: Session, bundle_key: str, *, mail: bool, **values: Any) -> None:
    """같은 알림이 있으면 만들지 않는다. 메일은 bundle_key가 같은 알림을 한 통으로 묶는다."""
    notification_id = session.scalar(
        insert(Notification)
        .values(id=uuid7(), **values)
        .on_conflict_do_nothing(constraint="uq_notifications_dedupe")
        .returning(Notification.id)
    )
    if notification_id is None or not mail:
        return
    user_id: uuid.UUID = values["user_id"]
    session.execute(
        insert(OutboundEmail)
        .values(id=uuid7(), user_id=user_id, bundle_key=bundle_key)
        .on_conflict_do_nothing(constraint="uq_outbound_emails_bundle")
    )
    email_id = session.scalar(
        select(OutboundEmail.id).where(
            OutboundEmail.user_id == user_id,
            OutboundEmail.bundle_key == bundle_key,
            OutboundEmail.status == "pending",
        )
    )
    session.get_one(Notification, notification_id).email_id = email_id


def _schedules(session: Session, day: date, mailable: set[uuid.UUID]) -> None:
    """산책과 오전 6시가 지나 등록한 오늘 일정은 remind_at이 비어 있어 알리지 않는다."""
    rows = session.execute(
        select(ScheduleOccurrence, Schedule)
        .join(Schedule, Schedule.id == ScheduleOccurrence.schedule_id)
        .join(User, User.id == Schedule.user_id)
        .where(
            User.status == "active",
            ScheduleOccurrence.status == "planned",
            ScheduleOccurrence.remind_at == _at_six(day),
        )
        .order_by(ScheduleOccurrence.start_time.asc().nulls_first(), ScheduleOccurrence.id)
    ).all()
    for row, schedule in rows:
        clock = f"{row.start_time:%H:%M} " if row.start_time else ""
        repeat = recurrence_text(schedule)
        _add(
            session,
            f"schedule:{day.isoformat()}",
            mail=schedule.user_id in mailable,
            user_id=schedule.user_id,
            pet_id=schedule.pet_id,
            notification_type="schedule",
            occurrence_id=row.id,
            dedupe_key=f"occurrence:{row.id}:{day.isoformat()}",
            remind_at=row.remind_at,
            title=f"오늘 {clock}{row.title_override or schedule.title}",
            body=f"{repeat}에 반복하는 일정이에요." if repeat else "오늘 예정된 일정이에요.",
            target_date=day,
        )


def _anniversaries(session: Session, day: date, mailable: set[uuid.UUID]) -> None:
    """생일과 입양일(P1, FR-072). 2월 29일은 평년에 2월 28일에 알린다."""
    pets = session.scalars(
        select(Pet)
        .join(User, User.id == Pet.user_id)
        .where(
            User.status == "active", or_(Pet.birth_date.is_not(None), Pet.adopted_on.is_not(None))
        )
    )
    for pet in pets.all():
        for kind, origin in (("birth", pet.birth_date), ("adopted", pet.adopted_on)):
            if origin is None or origin.year >= day.year:
                continue
            if clamp_day(day.year, origin.month, origin.day) != day:
                continue
            years = day.year - origin.year
            key = f"{kind}:{pet.id}:{day.year}"
            _add(
                session,
                key,
                mail=pet.user_id in mailable,
                user_id=pet.user_id,
                pet_id=pet.id,
                notification_type="anniversary",
                dedupe_key=key,
                remind_at=_at_six(day),
                title=f"오늘은 {pet.name}의 생일이에요!"
                if kind == "birth"
                else f"오늘은 {pet.name}의 입양일이에요!",
                body=f"{years}번째 생일을 축하해요."
                if kind == "birth"
                else f"함께한 지 {years}년이 됐어요.",
            )


def _inactive(session: Session, day: date, mailable: set[uuid.UUID]) -> None:
    """마지막 접속 뒤 7일마다(P1). 반려동물이 없는 계정에는 보내지 않는다."""
    rows = session.execute(
        select(User.id, User.last_seen_at)
        .join(Pet, Pet.user_id == User.id)
        .where(User.status == "active", User.last_seen_at.is_not(None))
    ).all()
    for user_id, last_seen_at in rows:
        last_seen = last_seen_at.astimezone(KST).date()
        days = (day - last_seen).days
        if days < _INACTIVE_DAYS or days % _INACTIVE_DAYS:
            continue
        key = f"inactive:{last_seen.isoformat()}:{days}"
        _add(
            session,
            key,
            mail=user_id in mailable,
            user_id=user_id,
            notification_type="inactive",
            dedupe_key=key,
            remind_at=_at_six(day),
            title="크럼비에 들른 지 일주일이 넘었어요",
            body="요즘 있었던 일을 짧게 남겨 보세요.",
        )


def _reports(session: Session, day: date) -> None:
    """막 끝난 주와 달의 리포트(P2, FR-072). 기록이 없거나 떠나보낸 아이이면 보내지 않는다.

    메일은 아직 보내지 않는다.
    """
    periods = report.due_periods(day)
    if not periods:
        return
    pets = session.scalars(
        select(Pet).join(User, User.id == Pet.user_id).where(User.status == "active")
    ).all()
    for pet in pets:
        if greeting.has_farewell(session, pet, _at_six(day)):
            continue
        for period, start, end in periods:
            found = report.claim(session, pet, period, start, end)
            if found is None:
                continue
            counts = (
                ("산책", found.counts.walk),
                ("병원", found.counts.vet),
                ("미용", found.counts.grooming),
            )
            what = "지난주" if period == "week" else f"{start.month}월"
            key = f"{REPORT_KEY}{period}:{start.isoformat()}:{pet.id}"
            _add(
                session,
                key,
                mail=False,
                user_id=pet.user_id,
                pet_id=pet.id,
                notification_type="stats_report",
                dedupe_key=key,
                remind_at=_at_six(day),
                title=f"{pet.name}의 {what} 이야기가 도착했어요",
                body=" · ".join(f"{name} {count}번" for name, count in counts if count),
                target_date=start,
            )
