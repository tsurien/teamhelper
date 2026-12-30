"""앞에서 말한 것을 기억해 대화를 잇는다. AI 없이 저장된 기록과 견준다.

- 같은 대화에서 방금 남긴 산책을 다시 말하면 새로 저장하지도, 다시 묻지도 않는다.
- 새로 알게 된 내용이 있으면 그 기록에 더한다. 시간이나 장소가 다르면 다른 활동으로 본다.
- "아까 말했잖아"처럼 항의하는 말은 기록에 적지 않는다.
"""

import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.schemas import ExtractedActivity
from app.chat.models import Conversation, Message
from app.core.clock import KST
from app.schedules.models import Schedule, ScheduleOccurrence

_WITHIN = timedelta(hours=3)  # 이보다 오래됐으면 아침과 저녁처럼 다른 활동일 수 있다(잠정값).
_KINDS = {"walk", "vet", "grooming"}
_AGAIN = re.compile(
    r"(?<![가-힣])또(?![가-힣])|다시\s|한\s*번\s*더|두\s*번째|세\s*번째|이번엔|이번에는|추가로|방금\s*또"
)
_LONG = re.compile(
    r"(?:(\d+)\s*시간|(한)\s*시간)(?:\s*(?:(\d+)\s*분|(반)))?|(\d+)\s*분(?!\s*(?:전|뒤|후))"
)
_PLACE = re.compile(
    r"([가-힣A-Za-z0-9]*(?:공원|골목|동네|놀이터|바다|천변|운동장))|([가-힣A-Za-z0-9]+)에서"
)

_BEFORE = r"(?:좀\s*전|조금\s*전|아까|방금|이미|앞에서|위에서|벌써|처음)(?:에|에도|도)?"
_COMPLAINT = re.compile(
    rf"{_BEFORE}.*(?:잖|다고\s*했|라고\s*했|말했|얘기했|이야기했|알려\s*줬)|"
    r"(?:했|말했|얘기했|알려\s*줬|왔|갔|이)잖|말했는데|왜\s*(?:또|자꾸|계속)\s*(?:물|묻)|또\s*(?:물어|묻)"
)
_HEAD = re.compile(rf"^\s*(?:(?:아니|내가|제가|그거|그건)\s*)*(?:{_BEFORE})?\s*")
_TAIL = re.compile(
    r"\s*(?:산책)?(?:했|갔|왔|다녀왔|걸었)?\s*(?:이?라고|다고)?\s*"
    r"(?:말했|얘기했|이야기했|알려\s*줬|했|이)?\s*(?:잖아요?|는데요?|어요?|다니까요?)[\s.!?ㅡ~]*$"
)


@dataclass
class Same:
    activity: Activity
    adds: str | None  # 앞 기록에 없던 내용


def find_same(
    session: Session,
    conversation: Conversation,
    message_id: uuid.UUID | None,
    item: ExtractedActivity,
    day: date,
    text: str,
    now: datetime,
) -> Same | None:
    """text는 이 활동을 말한 부분이다. 활동이 여럿이면 제목과 내용만 넣는다."""
    if item.activity_type not in _KINDS or _AGAIN.search(text):
        return None
    earlier = session.scalars(
        select(Activity)
        .join(Message, Message.id == Activity.source_message_id)
        .where(
            Message.conversation_id == conversation.id,
            Message.id != message_id,
            Activity.activity_type == item.activity_type,
            Activity.occurred_on == day,
            Activity.posted_at > now - _WITHIN,
        )
        .order_by(Activity.posted_at.desc(), Activity.id.desc())
    ).all()
    for activity in earlier:
        if (same := _compare(activity, item, text)) is not None:
            return same
    return None


def _compare(activity: Activity, item: ExtractedActivity, text: str) -> Same | None:
    known = f"{activity.raw_text or ''}\n{activity.description or ''}"
    pairs = [
        (activity.time_of_day, item.time_of_day),
        (activity.occurred_time, item.occurred_time),
        (minutes_in(known), minutes_in(text)),
    ]
    if any(old and new and old != new for old, new in pairs):
        return None
    old_places, new_places = places(known), places(text)
    is_known = all(any(new in old or old in new for old in old_places) for new in new_places)
    if old_places and new_places and not is_known:
        return None
    adds_detail = any(new and not old for old, new in pairs) or (new_places and not old_places)
    if activity.time_of_day is None:
        activity.time_of_day = item.time_of_day
    if activity.occurred_time is None:
        activity.occurred_time = item.occurred_time
    return Same(activity, (item.description or text.strip()) if adds_detail else None)


def day_of(now: datetime) -> date:
    return now.astimezone(KST).date()


def duration_in(text: str) -> str | None:
    """글에서 하나로 분명한 시간의 길이. "1시간 반"처럼 말한 그대로 준다."""
    found = {_to_minutes(match): match[0] for match in _LONG.finditer(text)}
    return " ".join(next(iter(found.values())).split()) if len(found) == 1 else None


def minutes_in(text: str) -> int | None:
    found = {_to_minutes(match) for match in _LONG.finditer(text)}
    return found.pop() if len(found) == 1 else None


def _to_minutes(match: re.Match[str]) -> int:
    hours = int(match[1]) if match[1] else 1 if match[2] else 0
    return hours * 60 + int(match[3] or 0) + (30 if match[4] else 0) + int(match[5] or 0)


def places(text: str) -> set[str]:
    return {match[1] or match[2] for match in _PLACE.finditer(text)} - {"앞", "위", "집", "현관"}


def only_duration(text: str) -> str | None:
    """ "40분"처럼 길이만 말하고, 무엇인지 알 수 없는 말."""
    found = _LONG.search(text)
    rest = text.replace(found[0], "") if found else text
    is_only = found and re.fullmatch(r"(?:한|약|정도|쯤|이야|이에요|요|[\s.!?~])*", rest)
    return found[0] if is_only else None


_DOSE = re.compile(r"더|이제|방금|약도|도\s*(?:먹|줬|주|투여|챙)|\d+\s*시")
_DAY_PART = re.compile(r"새벽|아침|점심|저녁|밤|오전|오후")
_MEDICINE = re.compile(r"([가-힣]{2,}(?:약|제))")


def is_same_dose(known: str, text: str) -> bool:
    """방금 말한 투약을 더 설명하는 말이면 True ("처방받은 약 한 번!"). 다른 약이거나 또 먹였으면 False."""
    if _AGAIN.search(text) or _DOSE.search(text):
        return False
    if not set(_DAY_PART.findall(text)) <= set(_DAY_PART.findall(known)):
        return False
    before, now = (set(_MEDICINE.findall(part)) - {"처방약"} for part in (known, text))
    return not (before and now and before != now)


_NOT_GIVEN = re.compile(r"(?:안|못)\s*(?:먹였|먹었|먹임|먹인|줬|주었|준|챙겼|챙겨\s*줬|투여했)\S*")
_GIVEN = re.compile(r"먹였|먹임|줬|주었|챙겼|투여했")


def is_dose_not_given(text: str) -> bool:
    """ "오늘은 약 안 먹였어". "안 먹으려 해서 겨우 먹였어"처럼 결국 먹인 말은 아니다."""
    return bool(_NOT_GIVEN.search(text)) and not _GIVEN.search(_NOT_GIVEN.sub("", text))


_CLOCK = re.compile(
    r"(새벽|아침|오전|낮|점심|오후|저녁|밤)?\s*(\d{1,2})\s*(?:시|:(?=\d{2}))\s*(?:(\d{1,2})\s*분?|(반))?"
)


def clock_in(text: str, *, is_daytime: bool) -> time | None:
    """글에 시각이 하나면 그 시각. 오전인지 오후인지 알 수 없으면 병원처럼 낮에 가는 곳만 낮으로 본다."""
    found = _CLOCK.findall(text)
    if len(found) != 1 or re.search(r"\d\s*시간", text):
        return None
    part, hour, minute = (
        found[0][0],
        int(found[0][1]),
        int(found[0][2] or (30 if found[0][3] else 0)),
    )
    if hour > 24 or minute > 59:
        return None
    if hour < 12 and (
        part in ("오후", "저녁")
        or (part in ("낮", "점심") and hour < 6)
        or (part == "밤" and hour > 5)
    ):
        hour += 12
    elif hour == 12 and part in ("새벽", "오전", "밤"):
        hour = 0
    elif not part and hour < 12:
        if not is_daytime:
            return None
        hour += 12 if hour < 8 else 0
    return time(hour % 24, minute)


_NUMBERS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
_TIMES = {
    kind: re.compile(rf"{name}(?:을|를|은|는)?\s*(\d|한|두|세|네|다섯)\s*번(?!\s*(?:째|더))")
    for kind, name in (("walk", "산책"), ("vet", "병원"), ("grooming", "미용"))
}


def times_said(kind: str, text: str) -> int:
    """ "산책 2번 했어"의 2. 말하지 않았으면 1."""
    found = _TIMES[kind].search(text) if kind in _TIMES else None
    if not found:
        return 1
    count = _NUMBERS.get(found[1]) or int(found[1])
    return count if 1 <= count <= 5 else 1


def says_again(text: str) -> bool:
    return bool(_AGAIN.search(text))


def find_untimed(
    session: Session, pet_id: uuid.UUID, title: str, kind: str, day: date
) -> tuple[ScheduleOccurrence, Schedule] | None:
    """같은 날의 같은 일정인데 시각만 비어 있는 것. 시각을 알게 되면 새로 만들지 않고 채운다."""
    query = (
        select(ScheduleOccurrence, Schedule)
        .join(Schedule, Schedule.id == ScheduleOccurrence.schedule_id)
        .where(
            Schedule.pet_id == pet_id,
            Schedule.schedule_type == kind,
            Schedule.rrule.is_(None),
            ScheduleOccurrence.occurs_on == day,
            ScheduleOccurrence.status == "planned",
            ScheduleOccurrence.start_time.is_(None),
        )
    )
    if kind not in ("vet", "grooming"):
        query = query.where(Schedule.title == title)
    rows = session.execute(query.limit(2)).all()
    return (rows[0][0], rows[0][1]) if len(rows) == 1 else None


def is_complaint(text: str) -> bool:
    return len(text) <= 60 and bool(_COMPLAINT.search(text))


def answer_in(text: str) -> str | None:
    """ "좀전에 40분 했다고 했잖아"에서 "40분"만 남긴다. 답이 될 내용이 없으면 None."""
    if match := _LONG.search(text):
        return match[0]
    rest = _TAIL.sub("", _HEAD.sub("", text)).strip(" .,!?~")
    is_answer = 1 < len(rest) <= 30 and not re.search(r"말|얘기|이야기|물어|묻|알려|산책", rest)
    return rest if is_answer and _TAIL.search(text) else None


def already_knows(known: str, answer: str) -> bool:
    if (minutes := minutes_in(answer)) is not None:
        return minutes_in(known) == minutes
    return "".join(answer.split()) in "".join(known.split())


def has_schedule(
    session: Session,
    pet_id: uuid.UUID,
    title: str,
    kind: str,
    day: date,
    at: object,
    rule: str | None,
) -> bool:
    """같은 날 같은 시각의 같은 일정이 이미 있는지. 병원과 미용은 제목이 달라도 같은 일정으로 본다."""
    query = (
        select(Schedule.id)
        .join(ScheduleOccurrence, ScheduleOccurrence.schedule_id == Schedule.id)
        .where(
            Schedule.pet_id == pet_id,
            Schedule.schedule_type == kind,
            ScheduleOccurrence.occurs_on == day,
            ScheduleOccurrence.status == "planned",
            ScheduleOccurrence.start_time.is_(None)
            if at is None
            else ScheduleOccurrence.start_time == at,
            Schedule.rrule.is_(None) if rule is None else Schedule.rrule == rule,
        )
    )
    if kind not in ("vet", "grooming") or rule:
        query = query.where(Schedule.title == title)
    return session.scalar(query.limit(1)) is not None
