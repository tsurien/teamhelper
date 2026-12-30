"""대화 관리: 지금 무슨 이야기를 하고 있고, 어떤 칸이 채워졌는지 (슬롯 필링).

- 기록은 말한 즉시 저장한다. 칸이 비어 있어도 기다리거나 재촉하지 않는다.
- 주제(topic)는 이 대화에서 방금 저장했거나 고친 기록이다. 30분이 지나거나 다른 이야기를 네 번 하면 접는다.
- 접힌 뒤에는 "아까 산책"처럼 콕 집어 말할 때만 찾아서 고친다.
- 같은 칸은 한 번만 묻는다. 모른다고 하거나 다른 이야기를 하면 다시 묻지 않는다.

conversation.follow_up에는 물은 것만 적는다. 채워진 값은 저장된 기록에서 읽으므로 둘이 어긋나지 않는다.
"""

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.schemas import SlotName, Topic
from app.chat import recall
from app.chat.models import Conversation, Message
from app.feed.models import FeedPost
from app.health.models import HealthNote, WeightMeasurement
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence
from app.schedules.service import remind_at_for

LIVE = timedelta(minutes=30)  # 잠정값
LIVE_TURNS = 4
_TURNS = 6
_EARLIER = 5
_NOTE_TITLES = {"symptom": "증상", "medication": "투약"}
_DAY_PARTS = {"morning": "아침", "afternoon": "오후", "evening": "저녁"}
_LABELS: dict[str, str] = {"duration": "시간", "place": "장소"}
_VISITS = {"vet", "grooming", "vaccination"}
_SINCE = re.compile(r"부터|처음|(\d+|며)\s*일째")
_WHERE = re.compile(r"(?<!현관)(?<!문앞)(?<!문 앞)에서|공원|골목|동네|놀이터|바다|(?<![가-힣])산에")
_NAMES = {
    "walk": "산책|걸었|공원",
    "vet": "병원|진료|검진",
    "grooming": "미용",
    "vaccination": "접종|주사|백신",
    "medication": "약|투약",
}
_POINTS_BACK = re.compile(r"아까|아깐|그때|저번|지난|방금|어제|그거|앞에")


@dataclass
class Asked:
    """마지막으로 물은 것과, 지금까지 물은 칸."""

    question: dict[str, Any] | None = None
    slots: dict[str, list[str]] = field(default_factory=dict)
    touched: dict[str, str] = field(default_factory=dict)

    @classmethod
    def read(cls, conversation: Conversation) -> "Asked":
        saved = conversation.follow_up or {}
        if "target" in saved:  # 예전 모양
            return cls(question=saved)
        return cls(saved.get("question"), saved.get("slots", {}), saved.get("touched", {}))

    def write(self, conversation: Conversation) -> None:
        # JSONB는 새 값을 넣어야 바뀐 것으로 본다.
        values = {"question": self.question, "slots": self.slots, "touched": self.touched}
        conversation.follow_up = values if any(values.values()) else None


@dataclass
class Live:
    """칸을 채울 수 있는 저장된 기록 하나."""

    record: Activity | HealthNote | ScheduleOccurrence | WeightMeasurement
    schedule: Schedule | None = None
    is_earlier: bool = False

    @property
    def kind(self) -> str:
        if isinstance(self.record, Activity):
            return self.record.activity_type
        if isinstance(self.record, WeightMeasurement):
            return "weight"
        return "schedule" if self.schedule else self.record.note_type

    @property
    def key(self) -> str:
        return key_of(self.schedule or self.record)

    def filled(self) -> dict[str, str]:
        if isinstance(self.record, Activity):
            return _activity_slots(self.record)
        if isinstance(self.record, HealthNote):
            return {"detail": self.record.content[:80], "date": self.record.noted_on.isoformat()}
        if isinstance(self.record, WeightMeasurement):
            return {
                "weight": f"{self.record.weight_kg.normalize():f}",
                "date": self.record.measured_on.isoformat(),
            }
        found = {"date": self.record.occurs_on.isoformat()}
        if self.record.start_time:
            found["time"] = self.record.start_time.strftime("%H:%M")
        return found

    def missing(self) -> list[SlotName]:
        return missing_slots(self.schedule or self.record)

    @property
    def title(self) -> str:
        if self.schedule:
            return self.schedule.title
        if isinstance(self.record, Activity):
            part = _DAY_PARTS.get(self.record.time_of_day or "")
            return f"{part} {self.record.title}" if part else self.record.title
        return "몸무게" if isinstance(self.record, WeightMeasurement) else _NOTE_TITLES[self.kind]

    def as_topic(self, number: int) -> Topic:
        return Topic(
            number=number,
            kind=self.kind,
            title=self.title,
            filled=self.filled(),
            missing=self.missing(),
            earlier=self.is_earlier,
        )


def key_of(record: Activity | HealthNote | Schedule | WeightMeasurement) -> str:
    kind = {
        Activity: "activity",
        HealthNote: "health_note",
        Schedule: "schedule",
        WeightMeasurement: "weight",
    }[type(record)]
    return f"{kind}:{record.id}"


# --- 채워진 칸 읽기 ---


def _line(description: str | None, label: str) -> str | None:
    found = re.search(rf"^{label}: (.+)$", description or "", re.MULTILINE)
    return found[1] if found else None


def _activity_slots(activity: Activity) -> dict[str, str]:
    now, said = activity.description or "", activity.raw_text or ""
    found: dict[str, str] = {"date": activity.occurred_on.isoformat()}
    if activity.occurred_time:
        found["time"] = activity.occurred_time.strftime("%H:%M")
    if activity.activity_type == "walk":
        if length := _line(now, "시간") or recall.duration_in(now) or recall.duration_in(said):
            found["duration"] = length
        names = sorted(recall.places(now) or recall.places(said))
        place = _line(now, "장소") or next(iter(names), None)
        if place or _WHERE.search(f"{said}\n{now}"):
            found["place"] = place or "말함"
    elif activity.description:
        found["detail"] = activity.description[:80]
    return found


def walk_details(activity: Activity) -> tuple[int | None, str | None]:
    """산책의 길이(분)와 장소. 말하지 않았으면 None."""
    found = _activity_slots(activity)
    place = found.get("place")
    return recall.minutes_in(found.get("duration", "")), None if place == "말함" else place


def missing_slots(record: Activity | HealthNote | Schedule) -> list[SlotName]:
    """물어볼 만한 빈칸. 앞의 것부터 묻는다. 진단을 유도하는 칸은 없다."""
    if isinstance(record, Schedule):
        is_open = record.schedule_type in _VISITS and record.start_time is None and not record.rrule
        return ["time"] if is_open else []
    if isinstance(record, WeightMeasurement):
        return []
    if isinstance(record, HealthNote):
        is_open = record.note_type == "symptom" and not _SINCE.search(record.content)
        return ["since"] if is_open else []
    found = _activity_slots(record)
    wanted = {"walk": ("duration", "place"), "vet": ("detail",), "grooming": ("detail",)}
    return [slot for slot in wanted.get(record.activity_type, ()) if slot not in found]


def question_for(record: Activity | HealthNote | Schedule, slot: str) -> str:
    if isinstance(record, Schedule):
        name = {"vet": "병원은", "grooming": "미용은", "vaccination": "접종은"}
        return f"{name[record.schedule_type]} 몇 시예요?"
    if isinstance(record, HealthNote):
        return "언제부터 그랬어요?"
    # 하루에 두 번 산책하기도 하므로, 시간대를 알면 어느 산책인지 함께 묻는다.
    part = _DAY_PARTS.get(record.time_of_day or "")
    walk = f"{part} 산책은" if part else "산책은"
    if slot == "duration":
        return f"{walk} 얼마나 했어요?"
    if slot == "place":
        return f"{walk} 어디로 다녀왔어요?"
    return "병원에서 무엇을 했어요?" if record.activity_type == "vet" else "어떤 미용을 했어요?"


# --- 지금 이야기하고 있는 기록 ---


def find_topics(
    session: Session, conversation: Conversation, pet: Pet, message: Message, now: datetime
) -> list[Live]:
    """최근 것부터 준다. 이 대화의 살아 있는 주제가 먼저이고, 콕 집어 말해야 쓰는 지난 기록이 뒤이다."""
    since = _live_since(session, conversation, message, now)
    touched = Asked.read(conversation).touched
    today = recall.day_of(now)
    rows: list[tuple[datetime, Live]] = []

    def add(live: Live, said_at: datetime | None) -> None:
        if again := touched.get(live.key):
            said_at = max(said_at or since, datetime.fromisoformat(again))
        live.is_earlier = said_at is None or said_at < since
        rows.append((said_at or datetime.min.replace(tzinfo=now.tzinfo), live))

    def in_talk(said_in: uuid.UUID | None, said_at: datetime | None) -> datetime | None:
        return said_at if said_in == conversation.id else None

    for activity, talk, at in session.execute(
        select(Activity, Message.conversation_id, Message.created_at)
        .outerjoin(Message, Message.id == Activity.source_message_id)
        .where(
            Activity.pet_id == pet.id,
            Activity.activity_type.in_(("walk", "vet", "grooming")),
            Activity.source_message_id.is_distinct_from(message.id),
            (Activity.occurred_on >= today - timedelta(days=1)) | (Message.created_at >= since),
        )
    ):
        add(Live(activity), in_talk(talk, at))
    for note, talk, at in session.execute(
        select(HealthNote, Message.conversation_id, Message.created_at)
        .join(Message, Message.id == HealthNote.source_message_id)
        .where(
            HealthNote.pet_id == pet.id,
            HealthNote.note_type.in_(("symptom", "medication")),
            HealthNote.source_message_id != message.id,
            Message.conversation_id == conversation.id,
            Message.created_at >= since,
        )
    ):
        add(Live(note), in_talk(talk, at))
    for row, schedule, talk, at in session.execute(
        select(ScheduleOccurrence, Schedule, Message.conversation_id, Message.created_at)
        .join(Schedule, Schedule.id == ScheduleOccurrence.schedule_id)
        .outerjoin(Message, Message.id == Schedule.source_message_id)
        .where(
            Schedule.pet_id == pet.id,
            Schedule.rrule.is_(None),
            Schedule.source_message_id.is_distinct_from(message.id),
            ScheduleOccurrence.status == "planned",
            ScheduleOccurrence.occurs_on >= today,
            (ScheduleOccurrence.occurs_on <= today + timedelta(days=7))
            | (Message.created_at >= since),
        )
    ):
        add(Live(row, schedule), in_talk(talk, at))

    # 몸무게는 하루에 하나라 어느 말에서 왔는지 남지 않는다. 방금 저장한 것만 고칠 수 있게 한다.
    for weight in session.scalars(
        select(WeightMeasurement).where(
            WeightMeasurement.pet_id == pet.id,
            WeightMeasurement.source == "chat",
            WeightMeasurement.updated_at >= since,
        )
    ):
        add(Live(weight), weight.updated_at)

    rows.sort(key=lambda pair: pair[0], reverse=True)
    live = [item for _, item in rows if not item.is_earlier]
    return live + [item for _, item in rows if item.is_earlier][:_EARLIER]


def _live_since(
    session: Session, conversation: Conversation, message: Message, now: datetime
) -> datetime:
    oldest = session.scalar(
        select(Message.created_at)
        .where(
            Message.conversation_id == conversation.id,
            Message.role == "user",
            Message.id != message.id,
        )
        .order_by(Message.created_at.desc())
        .offset(LIVE_TURNS - 1)
        .limit(1)
    )
    return max(oldest, now - LIVE) if oldest else now - LIVE


def recent_turns(session: Session, conversation: Conversation, message: Message) -> list[str]:
    """AI에게 보여 줄 바로 앞의 대화. 오래된 말부터이다."""
    rows = session.execute(
        select(Message.role, Message.content)
        .where(
            Message.conversation_id == conversation.id,
            Message.id != message.id,
            Message.created_at >= message.created_at - LIVE,
            Message.created_at <= message.created_at,
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(_TURNS)
    ).all()
    who = {"user": "보호자", "assistant": "크럼비"}
    return [f"{who[role]}: {content[:160]}" for role, content in reversed(rows)]


def is_pointed_at(live: Live, text: str) -> bool:
    """접힌 주제는 이름을 부르거나 "아까"라고 할 때만 고친다."""
    if not live.is_earlier:
        return True
    kind = live.schedule.schedule_type if live.schedule else live.kind
    title = live.schedule.title if live.schedule else ""
    names = _NAMES.get(kind)
    is_named = bool(names and re.search(names, text)) or bool(title and title in text)
    return is_named or (live.kind != "schedule" and bool(_POINTS_BACK.search(text)))


# --- 칸 채우기와 고치기 ---


def fill(session: Session, live: Live, slot: str, value: str, now: datetime) -> bool:
    """칸 하나를 채우거나 고친다. 값이 이상하면 아무것도 바꾸지 않고 False."""
    record = live.record
    if isinstance(record, Activity):
        done = _fill_activity(session, record, slot, value, recall.day_of(now))
    elif isinstance(record, WeightMeasurement):
        done = _fill_weight(record, slot, value)
    elif isinstance(record, HealthNote):
        done = _fill_note(record, slot, value, recall.day_of(now))
    else:
        done = _fill_schedule(record, live.schedule, slot, value, now)
    session.flush()
    return done


def _fill_activity(session: Session, row: Activity, slot: str, value: str, today: date) -> bool:
    if slot == "duration":
        length = recall.duration_in(value)
        if length is None:
            return False
        row.description = set_line(row.description, "시간", length)
        _fix_posts(session, row, "시간", length)
    elif slot == "place":
        if not 1 < len(value) <= 30:
            return False
        row.description = set_line(row.description, "장소", value)
        _fix_posts(session, row, "장소", value)
    elif slot == "date":
        day = parse_date(value)
        if day is None or day > today:
            return False
        row.occurred_on, row.date_source = day, "user"
        for post in session.scalars(select(FeedPost).where(FeedPost.activity_id == row.id)):
            post.activity_date, post.activity_date_source = day, "user"
    elif slot == "time":
        if (at := _time(value)) is None:
            return False
        row.occurred_time = at
    elif slot == "detail":
        row.description = f"{row.description}\n{value}" if row.description else value
    else:
        return False
    return True


def _fill_weight(row: WeightMeasurement, slot: str, value: str) -> bool:
    found = re.fullmatch(r"\s*(\d{1,3}(?:\.\d{1,2})?)\s*(?:kg)?\s*", value)
    if slot != "weight" or not found or not 0 < Decimal(found[1]) <= 150:
        return False
    row.weight_kg = Decimal(found[1])
    return True


def _fill_note(row: HealthNote, slot: str, value: str, today: date) -> bool:
    if slot in ("since", "detail"):
        row.content = f"{row.content}\n{value}"
        return True
    day = parse_date(value) if slot == "date" else None
    if day is None or day > today:
        return False
    row.noted_on = day
    return True


def _fill_schedule(
    row: ScheduleOccurrence, schedule: Schedule, slot: str, value: str, now: datetime
) -> bool:
    if slot == "time":
        if (at := _time(value)) is None:
            return False
        row.start_time = schedule.start_time = at
        return True
    day = parse_date(value) if slot == "date" else None
    if day is None or day < recall.day_of(now):
        return False
    row.occurs_on = row.original_date = schedule.starts_on = schedule.generated_until = day
    row.remind_at = remind_at_for(schedule.schedule_type, day, now)
    return True


def set_line(description: str | None, label: str, value: str) -> str:
    """ "시간: 40분"처럼 칸마다 한 줄로 적는다. 처음 한 말에 옛 값이 있으면 그 자리를 고친다."""
    kept = [
        line
        for line in (description or "").split("\n")
        if line and not line.startswith(f"{label}: ")
    ]
    for index, line in enumerate(kept):
        if not re.match(r"(?:시간|장소): ", line) and (fixed := _swap(line, label, value)):
            kept[index] = fixed
            return "\n".join(kept)
    return "\n".join([*kept, f"{label}: {value}"])


def _swap(line: str, label: str, value: str) -> str | None:
    """글 속의 옛 값이 하나로 분명하면 새 값으로 바꾼 글을 준다."""
    olds = {recall.duration_in(line)} if label == "시간" else recall.places(line)
    old = next(iter(olds)) if len(olds) == 1 else None
    return line.replace(old, value) if old and line.count(old) == 1 else None


def _fix_posts(session: Session, row: Activity, label: str, value: str) -> None:
    """피드에 올라간 글에도 옛 값이 남지 않게 한다."""
    for post in session.scalars(select(FeedPost).where(FeedPost.activity_id == row.id)):
        if post.content and (fixed := _swap(post.content, label, value)):
            post.content = fixed


def parse_date(value: str) -> date | None:
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _time(value: str) -> time | None:
    found = re.fullmatch(r"(\d{1,2}):([0-5]\d)(?::00)?", value.strip())
    return time(int(found[1]), int(found[2])) if found and int(found[1]) < 24 else None


def is_grounded(slot: str, value: str, text: str) -> bool:
    """장소, 길이, 내용은 보호자가 이번에 한 말이어야 한다. 앞의 대화나 AI의 짐작을 옮기지 않는다."""
    if slot == "weight":
        return value.removesuffix("kg").strip() in text
    if slot == "duration" and (said := set(re.findall(r"\d+", text))):
        return bool(said & set(re.findall(r"\d+", value)))
    if slot not in ("place", "detail", "since"):
        return True
    return "".join(value.split()) in "".join(text.split())
