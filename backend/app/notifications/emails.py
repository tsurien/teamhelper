"""알림 메일 보내기 (알림 정책 4장, 8장).

직접 쓴 일정 이름, 진료·처방 내용, 사진은 넣지 않는다. 허용한 유형 이름, 날짜, 시각만 쓴다.
처음 실패하면 15분 뒤 한 번만 다시 보내고, 또 실패하면 운영 담당자에게 알린다.
"""

import json
import logging
import re
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.auth.models import NotificationSettings, User
from app.core.config import get_settings
from app.core.mail import MailError, send_mail
from app.notifications.models import Notification, OutboundEmail
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence

logger = logging.getLogger("crumbie.mail")

RETRY_AFTER = timedelta(minutes=15)
MAX_ATTEMPTS = 2
_GENERIC = "오늘 예정된 일정이 있어요! 잊지 않으셨죠?"
_SAFE_TYPES = {
    "grooming": "미용",
    "hygiene": "위생 관리",
    "exercise": "운동",
    "care": "돌봄",
    "training": "교육",
    "outing": "외출",
}
# 일반 유형이어도 제목에 건강 단서가 있으면 유형 이름을 쓰지 않는다.
_HEALTH_HINT = re.compile(
    "병원|진료|진찰|치료|재활|수술|시술|입원|퇴원|처방|투약|약|주사|접종|백신|검사|검진|수의|"
    "질환|질병|증상|통증|염증|상처|피부|알레르기|종양|암|건강|요양|회복"
)


def _claim(session: Session, now: datetime) -> OutboundEmail | None:
    email = session.scalar(
        select(OutboundEmail)
        .where(OutboundEmail.status == "pending", OutboundEmail.next_attempt_at <= now)
        .order_by(OutboundEmail.next_attempt_at, OutboundEmail.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if email is None:
        session.rollback()
        return None
    if email.attempts >= MAX_ATTEMPTS:  # 두 번째로 보내다가 서버가 꺼졌다.
        email.status, email.error_code = "failed", "interrupted"
    else:
        # 보내기 전에 횟수를 먼저 저장해, 보내다가 꺼져도 끝없이 다시 보내지 않는다.
        email.attempts += 1
        email.next_attempt_at = now + RETRY_AFTER
    session.commit()
    return email


def _compose(session: Session, email: OutboundEmail) -> tuple[str, list[str]] | None:
    """(제목, 본문 줄). 알릴 일정이 모두 지워지거나 끝났으면 None."""
    rows = session.scalars(
        select(Notification).where(Notification.email_id == email.id).order_by(Notification.id)
    ).all()
    if not rows:
        return None
    if rows[0].notification_type != "schedule":
        return rows[0].title, [rows[0].title, rows[0].body]

    found = session.execute(
        select(ScheduleOccurrence, Schedule, Pet.name)
        .join(Schedule, Schedule.id == ScheduleOccurrence.schedule_id)
        .join(Pet, Pet.id == Schedule.pet_id)
        .where(
            ScheduleOccurrence.id.in_([row.occurrence_id for row in rows if row.occurrence_id]),
            ScheduleOccurrence.status == "planned",
        )
        .order_by(ScheduleOccurrence.start_time.asc().nulls_first(), ScheduleOccurrence.id)
    ).all()
    # 알림을 만든 뒤 날짜를 옮긴 회차는 오늘 일정이 아니다.
    today = {row.occurrence_id: row.target_date for row in rows}
    lines = [
        _schedule_line(row, schedule, pet_name)
        for row, schedule, pet_name in found
        if row.occurs_on == today[row.id]
    ]
    return ("오늘 예정된 일정이 있어요", lines) if lines else None


def _schedule_line(row: ScheduleOccurrence, schedule: Schedule, pet_name: str) -> str:
    when = f"{row.occurs_on.isoformat()} " + (
        f"{row.start_time:%H:%M}" if row.start_time else "종일"
    )
    name = _SAFE_TYPES.get(schedule.schedule_type)
    title = f"{schedule.title} {row.title_override or ''}"
    if name is None or _HEALTH_HINT.search(title):
        return f"{when} · {_GENERIC}"
    what = "미용하는 날이에요" if name == "미용" else f"{name} 일정이 있어요"
    return f"{when} · 오늘 {pet_name} {what}! 잊지 않으셨죠?"


def _notify_operator(email_id: uuid.UUID, error_code: str) -> bool:
    """회원 정보나 메일 내용 없이 발송 번호와 원인만 알린다. 알리지 못하면 False."""
    operator = get_settings().operator_email
    logger.error(json.dumps({"outbound_email_id": str(email_id), "error": error_code}))
    if not operator:
        return False
    try:
        send_mail(
            operator,
            "[크럼비 운영] 알림 메일 발송이 최종 실패했어요",
            f"발송 번호: {email_id}\n원인: {error_code}",
        )
    except MailError:
        return False
    return True


def _send(session: Session, email: OutboundEmail) -> None:
    """보내기 직전에 회원 상태, 주소 확인, 수신 여부, 일정을 다시 확인한다."""
    address = session.scalar(
        select(NotificationSettings.email)
        .join(User, User.id == NotificationSettings.user_id)
        .where(
            NotificationSettings.user_id == email.user_id,
            NotificationSettings.email_enabled,
            NotificationSettings.email_verified_at.is_not(None),
            User.status == "active",
        )
    )
    content = _compose(session, email) if address else None
    if address is None or content is None:
        email.status = "cancelled"
        session.commit()
        return
    title, lines = content
    link = f"{get_settings().app_base_url.rstrip('/')}/notifications"
    body = "\n".join([*lines, "", f"자세한 내용은 크럼비에 로그인해서 확인해 주세요.\n{link}"])
    try:
        send_mail(address, f"[크럼비] {title}", body)
    except MailError as error:
        email.error_code = str(error)[:50]
        if email.attempts >= MAX_ATTEMPTS:
            email.status = "failed"
    else:
        email.status, email.sent_at, email.error_code = "sent", datetime.now(UTC), None
    session.commit()


def send_due(engine: Engine, now: datetime | None = None) -> int:
    """보낼 때가 된 메일을 모두 처리하고 개수를 준다."""
    now, count = now or datetime.now(UTC), 0
    with Session(engine, expire_on_commit=False) as session:
        while email := _claim(session, now):
            count += 1
            if email.status == "pending":
                _send(session, email)
            if email.status == "failed" and _notify_operator(email.id, email.error_code or ""):
                email.operator_notified_at = datetime.now(UTC)
                session.commit()
    return count
