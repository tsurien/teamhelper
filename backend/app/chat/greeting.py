"""새 대화를 열었을 때 지난 기록을 보고 먼저 건네는 인사 (API-101).

- 예정된 일정, 지난 투약, 최근 증상, 최근 활동 순으로 보고 하나만 말한다.
- 정해진 문장에 저장된 값을 넣는다. AI를 부르지 않고, 아무것도 저장하지 않는다.
- 기록이 없다고 지적하지 않는다. 버튼은 입력창에 글을 채울 뿐이고 보호자가 보내야 저장된다.
- 떠나보낸 이야기를 남긴 적이 있으면 묻지 않는다.
"""

import re
from collections.abc import Iterator, Sequence
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.chat import tone
from app.chat.models import Conversation, Message
from app.chat.schemas import Greeting, GreetingReply
from app.core.clock import KST
from app.health.models import HealthNote
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence

# 달마다 먹이는 예방약만 다시 묻는다. 처방약은 언제까지 먹이는지 알 수 없다.
_MONTHLY = re.compile(r"심장\s*사상충|사상충|구충|외부\s*기생충|진드기")
_MONTHLY_DAYS = (27, 45)
_SYMPTOM_DAYS = 7
_ACTIVITY_DAYS = 7
_QUOTE = 30
_ACTIVITIES = {"walk": "산책", "vet": "병원 다녀온 일", "grooming": "미용한 일"}
_FAREWELL_LOOK_BACK = timedelta(days=365)
_FAREWELL_MESSAGES = 300


def find(session: Session, pet: Pet, now: datetime, seen: Sequence[str] = ()) -> Greeting:
    today = now.astimezone(KST).date()
    if has_farewell(session, pet, now):
        return Greeting(
            key="quiet",
            text=f"다시 와 주셔서 고마워요. {pet.name} 이야기, 언제든 편하게 들려주세요.",
            replies=[],
        )
    hello = _hello(now)
    for greeting in _candidates(session, pet, today):
        if greeting.key not in seen:
            return greeting.model_copy(update={"text": f"{hello} {greeting.text}"})
    return Greeting(key="hello", text=f"{hello} 오늘 {pet.name}의 하루는 어땠나요?", replies=[])


def has_farewell(session: Session, pet: Pet, now: datetime) -> bool:
    """최근 1년 안에 이 아이를 떠나보냈다고 말한 적이 있는지 본다."""
    texts = session.scalars(
        select(Message.content)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.pet_id == pet.id,
            Message.role == "user",
            Message.created_at > now - _FAREWELL_LOOK_BACK,
        )
        .order_by(Message.created_at.desc())
        .limit(_FAREWELL_MESSAGES)
    )
    return any(tone.is_farewell_of(text, pet.name) for text in texts)


def _candidates(session: Session, pet: Pet, today: date) -> Iterator[Greeting]:
    for pick in (_schedule, _medication, _symptom, _activity):
        if greeting := pick(session, pet, today):
            yield greeting


def _schedule(session: Session, pet: Pet, today: date) -> Greeting | None:
    """내일 일정. 오늘과 지난 일정은 먼저 묻기(check_in.py)가 맡는다."""
    found = session.execute(
        select(ScheduleOccurrence, Schedule)
        .join(Schedule, Schedule.id == ScheduleOccurrence.schedule_id)
        .where(
            Schedule.pet_id == pet.id,
            Schedule.schedule_type != "walk",
            ScheduleOccurrence.status == "planned",
            ScheduleOccurrence.occurs_on == today + timedelta(days=1),
        )
        .order_by(ScheduleOccurrence.start_time.nulls_last(), ScheduleOccurrence.id)
        .limit(1)
    ).first()
    if found is None:
        return None
    row, schedule = found
    text = f"내일 ‘{row.title_override or schedule.title}’ 일정이 있어요."
    if row.start_time is None and schedule.schedule_type in ("vet", "grooming"):
        name = "병원" if schedule.schedule_type == "vet" else "미용"
        text += f" 몇 시인지 “내일 {name}은 3시야”처럼 알려 주시면 같이 적어 둘게요."
    elif schedule.schedule_type == "vet":
        text += " 병원에서 물어볼 증상이 있으면 미리 남겨 두시겠어요?"
    else:
        text += " 오늘 있었던 일도 편하게 들려주세요."
    return Greeting(key=f"schedule:{row.id}", text=text, replies=[])


def _medication(session: Session, pet: Pet, today: date) -> Greeting | None:
    notes = session.scalars(
        select(HealthNote)
        .where(
            HealthNote.pet_id == pet.id,
            HealthNote.note_type == "medication",
            HealthNote.noted_on > today - timedelta(days=_MONTHLY_DAYS[1]),
        )
        .order_by(HealthNote.noted_on.desc(), HealthNote.id.desc())
    )
    # 예방약 가운데 가장 최근 기록만 본다. 이미 이번 달 것을 남겼으면 묻지 않는다.
    note = next((note for note in notes if _MONTHLY.search(note.content)), None)
    if note is None or (today - note.noted_on).days < _MONTHLY_DAYS[0]:
        return None
    name = "심장사상충 약" if "사상충" in note.content else "기생충 예방약"
    return Greeting(
        key=f"note:{note.id}",
        text=f"{note.noted_on.month}월 {note.noted_on.day}일에 {name}을 챙겼다고 남겨 주셨어요. "
        "그 뒤에도 챙기셨나요?",
        replies=[GreetingReply(label="네, 챙겼어요", text=f"오늘 {name} 챙겨 줬어")],
    )


def _symptom(session: Session, pet: Pet, today: date) -> Greeting | None:
    note = session.scalar(
        select(HealthNote)
        .where(HealthNote.pet_id == pet.id, HealthNote.note_type != "medication")
        .order_by(HealthNote.noted_on.desc(), HealthNote.id.desc())
        .limit(1)
    )
    if note is None or note.note_type != "symptom" or tone.is_recovered(note.content):
        return None
    days = (today - note.noted_on).days
    if not 1 <= days <= _SYMPTOM_DAYS:
        return None
    when, quote = "어제" if days == 1 else f"{days}일 전에", _quote(note.content)
    return Greeting(
        key=f"note:{note.id}",
        text=f"{when} “{quote}”라고 남겨 주셨어요. 지금은 좀 어떤가요?",
        replies=[
            GreetingReply(label="괜찮아졌어요", text=f"“{quote}”라고 했던 건 이제 괜찮아졌어"),
            GreetingReply(label="아직 그래요", text=f"“{quote}”라고 했던 게 오늘도 그래"),
        ],
    )


def _activity(session: Session, pet: Pet, today: date) -> Greeting | None:
    activity = session.scalar(
        select(Activity)
        .where(
            Activity.pet_id == pet.id,
            Activity.occurred_on.between(
                today - timedelta(days=_ACTIVITY_DAYS), today - timedelta(days=1)
            ),
        )
        .order_by(Activity.occurred_on.desc(), Activity.id.desc())
        .limit(1)
    )
    if activity is None:
        return None
    days = (today - activity.occurred_on).days
    what = _ACTIVITIES.get(activity.activity_type) or f"‘{activity.title}’ 이야기"
    return Greeting(
        key=f"activity:{activity.id}",
        text=f"{'어제' if days == 1 else f'{days}일 전'} {tone.with_object(what)} 남겨 주셨어요. "
        f"오늘 {pet.name}의 하루는 어땠나요?",
        replies=[],
    )


def _quote(content: str) -> str:
    """이어서 더한 내용은 빼고 처음 남긴 한 줄만 쓴다."""
    line = " ".join(content.split("\n", 1)[0].split()).strip("“”\"'")
    return line if len(line) <= _QUOTE else f"{line[:_QUOTE]}…"


def _hello(now: datetime) -> str:
    hour = now.astimezone(KST).hour
    if 5 <= hour < 11:
        return "좋은 아침이에요!"
    return "안녕하세요!" if 11 <= hour < 18 else "좋은 저녁이에요!"
