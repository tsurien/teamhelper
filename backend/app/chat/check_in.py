"""일정이 끝났을 때 먼저 묻는 확인 질문.

- 접속했을 때 부른다. 시각이 있는 일정은 그 시각이 지난 뒤에, 없으면 그날 바로 묻는다.
- 일정 하나에 한 번만 묻고, 답하지 않아도 다시 묻지 않는다. 산책 일정은 묻지 않는다.
- 질문은 정해진 문장에 저장된 값을 넣어 만든다. AI를 부르지 않는다.
- 윈도우 알림과 받은 알림에는 일정 제목을 넣지 않는다. 화면을 다른 사람이 볼 수 있다 (NFR-025).
"""

import uuid
from datetime import date, datetime, time, timedelta

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.auth.models import User
from app.chat import cards, greeting
from app.chat.models import Conversation
from app.chat.replies import add_reply
from app.chat.schemas import CardAction, CheckIn
from app.core.clock import KST
from app.core.ids import uuid7
from app.notifications.models import Notification
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence

PENDING_TYPE = "check_in"
KEY_PREFIX = "checkin:"
# 오늘과 어제의 일정만 묻는다. 더 지난 일은 갑자기 묻지 않는다.
_LOOK_BACK = timedelta(days=1)
_VISITS = {"vet": "병원", "grooming": "미용"}


def find(session: Session, user: User, pet: Pet, now: datetime) -> CheckIn | None:
    # 두 창에서 동시에 불러도 한 번만 묻도록 잠근다.
    session.execute(select(Pet.id).where(Pet.id == pet.id).with_for_update())
    if greeting.has_farewell(session, pet, now):  # 떠나보낸 아이의 일정을 묻지 않는다.
        return None
    local = now.astimezone(KST)
    today, clock = local.date(), local.time()
    if waiting := _waiting(session, pet, today):
        return waiting

    rows = session.execute(
        select(ScheduleOccurrence, Schedule)
        .join(Schedule, Schedule.id == ScheduleOccurrence.schedule_id)
        .where(
            Schedule.pet_id == pet.id,
            Schedule.schedule_type != "walk",
            ScheduleOccurrence.status == "planned",
            ScheduleOccurrence.occurs_on.between(today - _LOOK_BACK, today),
        )
        .order_by(
            ScheduleOccurrence.occurs_on.desc(),
            ScheduleOccurrence.start_time.desc().nulls_last(),
            ScheduleOccurrence.id,
        )
    ).all()
    for row, schedule in rows:
        is_due = row.occurs_on < today or row.start_time is None or row.start_time <= clock
        if is_due and not _is_settled(session, user, pet, row, schedule):
            return _ask(session, user, pet, row, schedule, now, today)
    later = [
        (row, schedule)
        for row, schedule in rows
        if row.occurs_on == today and row.start_time and row.start_time > clock
    ]
    return _upcoming(*later[-1]) if later else None


def _waiting(session: Session, pet: Pet, today: date) -> CheckIn | None:
    """이미 물었고 아직 답을 받지 못한 질문."""
    row = session.scalar(
        select(Conversation)
        .where(
            Conversation.pet_id == pet.id,
            Conversation.state == "awaiting_clarification",
            Conversation.pending_payload["type"].astext == PENDING_TYPE,
            Conversation.pending_payload["fields"]["until"].astext >= today.isoformat(),
        )
        .order_by(Conversation.last_message_at.desc())
        .limit(1)
    )
    if row is None:
        return None
    fields = row.pending_payload["fields"]
    return CheckIn(
        kind="ask",
        key=fields["occurrence_id"],
        title=fields["public_title"],
        body=_PUBLIC_BODY,
        conversation_id=row.id,
        target_date=fields["occurs_on"],
    )


def _is_settled(
    session: Session, user: User, pet: Pet, row: ScheduleOccurrence, schedule: Schedule
) -> bool:
    """이미 물었거나, 챗봇에서 먼저 다녀왔다고 말한 일정이다."""
    asked = exists().where(
        Notification.user_id == user.id,
        Notification.dedupe_key.startswith(f"{KEY_PREFIX}{row.id}"),
    )
    told = exists().where(
        Activity.pet_id == pet.id,
        Activity.activity_type == schedule.schedule_type,
        Activity.occurred_on == row.occurs_on,
    )
    return bool(session.scalar(select(asked | told)))


_PUBLIC_BODY = "챗봇에서 답해 주시면 기록으로 남겨 드릴게요."


def _day_name(day: date, today: date) -> str:
    return "오늘" if day == today else "어제"


def _clock_text(value: time) -> str:
    hour = value.hour % 12 or 12
    minute = f" {value.minute}분" if value.minute else ""
    return f"{'오전' if value.hour < 12 else '오후'} {hour}시{minute}"


def _ask(
    session: Session,
    user: User,
    pet: Pet,
    row: ScheduleOccurrence,
    schedule: Schedule,
    now: datetime,
    today: date,
) -> CheckIn:
    day, title = _day_name(row.occurs_on, today), row.title_override or schedule.title
    if place := _VISITS.get(schedule.schedule_type):
        public = question = f"{day} {place} 다녀오셨나요?"
        yes = "네, 다녀왔어요"
    else:
        public, question = f"{day} 일정은 잘 마치셨나요?", f"{day} ‘{title}’ 일정은 잘 마치셨나요?"
        yes = "네, 했어요"

    conversation = Conversation(
        id=uuid7(), user_id=user.id, pet_id=pet.id, created_by=user.id, title=question[:60]
    )
    session.add(conversation)
    session.flush()
    token = conversation.id.hex[-12:]
    actions = [
        CardAction(id=f"yes.{token}", label=yes),
        CardAction(id=f"cancel.{token}", label="아직이에요"),
    ]
    body = f"{pet.name}의 ‘{title}’ 일정이 있었어요. 답해 주시면 기록으로 남겨 드릴게요."
    add_reply(session, conversation, [cards.check_in(question, body, actions)], after=now)
    conversation.state = "awaiting_clarification"
    conversation.pending_payload = {
        "type": PENDING_TYPE,
        "fields": {
            "occurrence_id": str(row.id),
            "occurs_on": row.occurs_on.isoformat(),
            "until": (row.occurs_on + _LOOK_BACK).isoformat(),
            "public_title": public,
        },
        "missing": ["answer"],
        "question": question,
        "actions": {action.id: action.label for action in actions},
    }
    session.add(
        Notification(
            user_id=user.id,
            pet_id=pet.id,
            notification_type="schedule",
            occurrence_id=row.id,
            dedupe_key=f"{KEY_PREFIX}{row.id}:{conversation.id}",
            remind_at=now,
            title=public,
            body=_PUBLIC_BODY,
            target_date=row.occurs_on,
        )
    )
    session.commit()
    return CheckIn(
        kind="ask",
        key=str(row.id),
        title=public,
        body=_PUBLIC_BODY,
        conversation_id=conversation.id,
        target_date=row.occurs_on,
    )


def _upcoming(row: ScheduleOccurrence, schedule: Schedule) -> CheckIn:
    name = _VISITS.get(schedule.schedule_type)
    return CheckIn(
        kind="upcoming",
        key=f"{row.id}:upcoming",
        title=f"오늘 {_clock_text(row.start_time)}에 {f'{name} ' if name else ''}일정이 있어요",
        body="캘린더에서 확인해 보세요.",
        conversation_id=None,
        target_date=row.occurs_on,
    )


def conversation_of(dedupe_key: str) -> uuid.UUID | None:
    """받은 알림을 누르면 그 질문이 있는 대화를 연다."""
    if not dedupe_key.startswith(KEY_PREFIX):
        return None
    return uuid.UUID(dedupe_key.rsplit(":", 1)[1])
