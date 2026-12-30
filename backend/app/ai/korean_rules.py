"""낱말과 정규식만으로 한국어 날짜·시각·반복·검색 조건을 읽는다. 가짜 AI가 쓴다.

뜻을 이해하지 못하므로 정해 둔 말투만 읽는다. 정확한 해석은 실제 AI가 맡는다.
"""

import calendar
import re
from datetime import date, time, timedelta

from app.ai.schemas import (
    ActivityType,
    ExtractedSchedule,
    RecordContext,
    ScheduleType,
    SlotName,
    SlotUpdate,
    Topic,
)
from app.core.schemas import SearchConditions

_WEEKDAYS = "월화수목금토일"
_RRULE_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_KOREAN_DAYS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "일주일": 7, "보름": 15}
_UNIT_DAYS = {"일": 1, "주일": 7, "주": 7}
_SPAN = r"(?:(\d+)\s*(일|주일|주|개월|달|년)|(하루|이틀|사흘|나흘|일주일|보름|한\s*달))"

ACTIVITY_WORDS: dict[str, ActivityType] = {
    "산책": "walk",
    "병원": "vet",
    "재진": "vet",
    "진료": "vet",
    "미용": "grooming",
}
_SCHEDULE_WORDS: tuple[tuple[str, ScheduleType, str], ...] = (
    ("재진", "vet", "재진"),
    ("심장사상충", "medication", "심장사상충 예방약"),
    ("구충", "medication", "구충제"),
    ("접종", "vaccination", "예방접종"),
    ("백신", "vaccination", "예방접종"),
    ("투약", "medication", "투약"),
    ("약", "medication", "약 먹이기"),
    ("병원", "vet", "병원 방문"),
    ("진료", "vet", "병원 방문"),
    ("검진", "vet", "건강검진"),
    ("미용", "grooming", "미용"),
    ("목욕", "hygiene", "목욕"),
    ("양치", "hygiene", "양치"),
    ("발톱", "hygiene", "발톱 깎기"),
    ("산책", "walk", "산책"),
    ("수영", "exercise", "수영"),
    ("운동", "exercise", "운동"),
    ("유치원", "care", "유치원"),
    ("호텔", "care", "호텔"),
    ("훈련", "training", "훈련"),
    ("교육", "training", "교육"),
    ("여행", "outing", "여행"),
    ("소풍", "outing", "소풍"),
)
TAG_WORDS = (
    "공원",
    "첫눈",
    "눈밭",
    "바다",
    "계곡",
    "카페",
    "골목",
    "현관",
    "이불",
    "집",
    "목욕",
    "간식",
    "장난감",
    "꼬리",
    "친구",
    "낮잠",
)


def _add_months(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _after(day: date, match: re.Match[str], start: int) -> date:
    """_SPAN에 맞은 만큼 지난 날짜."""
    number, unit, word = match[start], match[start + 1], match[start + 2]
    if word:
        plain = "".join(word.split())
        return _add_months(day, 1) if plain == "한달" else day + timedelta(_KOREAN_DAYS[plain])
    if unit in ("개월", "달"):
        return _add_months(day, int(number))
    if unit == "년":
        return _add_months(day, int(number) * 12)
    return day + timedelta(days=int(number) * _UNIT_DAYS[unit])


def _real_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def find_date(text: str, today: date, *, future: bool = False) -> date | None:
    """글에 나온 날짜 하나. future면 해가 없는 날짜를 오늘 이후로 본다."""
    for word, days in (
        ("그저께", -2),
        ("그제", -2),
        ("어제", -1),
        ("어젯밤", -1),
        ("모레", 2),
        ("내일", 1),
    ):
        if word in text:
            return today + timedelta(days=days)
    if match := re.search(r"(20\d\d)[-.년]\s*(\d{1,2})[-.월]\s*(\d{1,2})", text):
        return _real_date(int(match[1]), int(match[2]), int(match[3]))
    if match := re.search(r"(\d{1,2})월\s*(\d{1,2})일", text):
        found = _real_date(today.year, int(match[1]), int(match[2]))
        if found and future and found < today:
            return _real_date(today.year + 1, found.month, found.day)
        if found and not future and found > today:
            return _real_date(today.year - 1, found.month, found.day)
        return found
    if match := re.search(_SPAN + r"\s*(뒤|후|있다가)", text):
        return _after(today, match, 1)
    if match := re.search(r"(\d{1,2})일\s*전", text):
        return today - timedelta(days=int(match[1]))
    if match := re.search(r"(다다음|다음|이번|지난)\s*주\s*([월화수목금토일])요일", text):
        weeks = {"다다음": 2, "다음": 1, "이번": 0, "지난": -1}[match[1]]
        monday = today - timedelta(days=today.weekday())
        return monday + timedelta(weeks=weeks, days=_WEEKDAYS.index(match[2]))
    if future and find_rule(text) is None and (match := re.search(r"([월화수목금토일])요일", text)):
        return today + timedelta(days=(_WEEKDAYS.index(match[1]) - today.weekday()) % 7)
    if "오늘" in text:
        return today
    return None


def find_times(text: str) -> list[time]:
    """ "아침 8시, 저녁 8시 반"처럼 말한 시각을 모두 준다."""
    found: list[time] = []
    pattern = (
        r"(오전|아침|새벽|오후|낮|점심|저녁|밤)?\s*(\d{1,2})"
        r"(?:시(?!간)\s*(?:(\d{1,2})분|(반))?|:(\d{2}))"
    )
    for part, hour_text, minute, half, clock in re.findall(pattern, text):
        hour = int(hour_text)
        if part in ("오후", "낮", "점심", "저녁", "밤") and hour < 12:
            hour += 12
        elif not part and not clock and 1 <= hour <= 6:  # "3시에 병원"은 오후로 본다.
            hour += 12
        minutes = 30 if half else int(minute or clock or 0)
        if hour < 24 and minutes < 60:
            found.append(time(hour, minutes))
    return list(dict.fromkeys(found))


def find_rule(text: str) -> str | None:
    if match := re.search(r"(\d{1,2})\s*(일|주|주일|개월|달|년)\s*(마다|에\s*한\s*번)", text):
        names = {"일": "DAILY", "개월": "MONTHLY", "달": "MONTHLY", "년": "YEARLY"}
        return f"FREQ={names.get(match[2], 'WEEKLY')};INTERVAL={int(match[1])}"
    if match := re.search(r"(격주|매주)\s*((?:[월화수목금토일](?:요일)?[,\s·과와랑]*)*)", text):
        days = [
            _RRULE_DAYS[_WEEKDAYS.index(day)]
            for day in re.findall(r"([월화수목금토일])(?:요일)?", match[2].replace("요일", ""))
        ]
        rule = "FREQ=WEEKLY" + (";INTERVAL=2" if match[1] == "격주" else "")
        return rule + (f";BYDAY={','.join(days)}" if days else "")
    if match := re.search(r"(?:매월|매달|달마다)\s*(\d{1,2})일", text):
        return f"FREQ=MONTHLY;BYMONTHDAY={int(match[1])}"
    for word, name in (
        ("매일", "DAILY"),
        ("날마다", "DAILY"),
        ("매월", "MONTHLY"),
        ("매달", "MONTHLY"),
        ("한 달에 한 번", "MONTHLY"),
        ("매년", "YEARLY"),
        ("해마다", "YEARLY"),
    ):
        if word in text:
            return f"FREQ={name}"
    return None


_PAST = re.compile(
    r"[가-힣]*(았|었|였|했|렸|졌|갔|왔|봤|났|랐|뻗었|됐)(어|다|네|지|음|고|는데|습니다)"
)
_PLAN = re.compile(r"예약|일정|재진|야\s*(?:해|돼|하)|할 거|하기로|예정|잡았|잡혔|알려\s*줘|등록")


def is_past(text: str) -> bool:
    return _PAST.search(text) is not None


def find_schedules(text: str, today: date) -> list[ExtractedSchedule]:
    """한 문장에서 앞으로의 일정을 찾는다. 이미 한 일이면 빈 목록."""
    if "?" in text or (is_past(text) and not re.search(r"예약했|잡았|잡혔|하기로", text)):
        return []
    rule = find_rule(text)
    day = find_date(text, today, future=True)
    span = re.search(_SPAN + r"\s*(?:동안|간)", text)
    if span and _PLAN.search(text):
        rule = rule or "FREQ=DAILY"
    if rule is None and (day is None or day < today) and not _PLAN.search(text):
        return []
    # "예약"의 "약"은 먹이는 약이 아니다.
    named = text.replace("예약", "")
    found = next((item for item in _SCHEDULE_WORDS if item[0] in named), None)
    if found is None and rule is None and day is None:
        return []
    if day == today and rule is None and not _PLAN.search(text):
        return []
    kind, title = (found[1], found[2]) if found else ("other", _short_title(text))
    ends_on = None
    if span and rule:
        ends_on = _after(day or today, span, 1) - timedelta(days=1)
    starts_on = day or (today if rule else None)
    times: list[time | None] = list(find_times(text)) or [None]
    titles = [title] * len(times)
    if times == [None] and "아침" in text and "저녁" in text:
        times, titles = [None, None], [f"{title} (아침)", f"{title} (저녁)"]
    return [
        ExtractedSchedule(
            title=name,
            schedule_type=kind,
            starts_on=starts_on,
            start_time=start_time,
            rrule=rule,
            ends_on=ends_on,
        )
        for name, start_time in zip(titles, times, strict=True)
    ]


def _short_title(text: str) -> str:
    return " ".join(text.split())[:60]


def find_tags(text: str) -> list[str]:
    return [word for word in TAG_WORDS if re.search(rf"(?<![가-힣]){word}", text)]


# --- 검색 ---

_SEASONS = {"봄": (3, 5), "여름": (6, 8), "가을": (9, 11), "겨울": (12, 2)}
_SEARCH_NOISE = re.compile(
    r"(사진|기록|게시물|피드|찾아|보여|검색|줘|주세요|알려|있어|있는|있던|찍은|갔던|했던|했을|때|"
    r"작년|올해|재작년|지난달|이번|지난|달|주|그중|중에|중에서|거기서|에서|그|만|만요|좀|다시|\d+년?|\d+월|"
    r"어제|오늘|봄|여름|가을|겨울|전체|모두|전부|모아)+"
)
_PARTICLE = re.compile(r"(에서|이랑|하고|에게|으로|에|은|는|이|가|을|를|의|랑|과|와|도|만|한|간)$")


def is_search(text: str) -> bool:
    return bool(re.search(r"(사진|기록|게시물|피드).*(찾아|보여|검색|모아)|(찾아|보여)\s*줘", text))


def _period(text: str, today: date) -> tuple[date | None, date | None]:
    year = next(
        (
            today.year + shift
            for word, shift in (("재작년", -2), ("작년", -1), ("올해", 0))
            if word in text
        ),
        None,
    )
    if match := re.search(r"(20\d\d)", text):
        year = int(match[1])
    if match := re.search(r"(?<!\d)(\d{1,2})월\s*(\d{1,2})일", text):
        day = _real_date(year or today.year, int(match[1]), int(match[2]))
        if day and not year and day > today:
            day = _real_date(today.year - 1, day.month, day.day)
        return day, day
    first = last = None
    if match := re.search(r"(?<!\d)(1[0-2]|[1-9])월", text):
        month = int(match[1])
        first = date(year or (today.year if month <= today.month else today.year - 1), month, 1)
        last = _add_months(first, 1) - timedelta(days=1)
    elif season := next((value for word, value in _SEASONS.items() if word in text), None):
        start = year or (today.year if season[0] <= today.month else today.year - 1)
        first = date(start, season[0], 1)
        last = _add_months(first, 3) - timedelta(days=1)
    elif year:
        first, last = date(year, 1, 1), date(year, 12, 31)
    elif "지난달" in text or "이번 달" in text:
        first = _add_months(today.replace(day=1), -1 if "지난달" in text else 0)
        last = _add_months(first, 1) - timedelta(days=1)
    elif "지난주" in text or "지난 주" in text or "이번 주" in text:
        monday = today - timedelta(days=today.weekday())
        first = monday if "이번 주" in text else monday - timedelta(days=7)
        last = first + timedelta(days=6)
    elif "어제" in text or "오늘" in text:
        first = last = today - timedelta(days=1) if "어제" in text else today
    return first, last


def search_conditions(
    text: str, today: date, last: SearchConditions | None = None
) -> SearchConditions:
    """이어서 찾는 말이면 새로 말한 조건만 이전 조건에 더하거나 바꾼다."""
    date_from, date_to = _period(text, today)
    types: list[ActivityType] = list(
        dict.fromkeys(kind for word, kind in ACTIVITY_WORDS.items() if word in text)
    )
    words = []
    for raw in re.findall(r"[가-힣A-Za-z]+", text):
        word = _PARTICLE.sub("", raw) if len(raw) > 2 else raw
        if len(word) < 2 or _SEARCH_NOISE.fullmatch(word) or word in ACTIVITY_WORDS:
            continue
        words.append(word)
    found = SearchConditions(
        date_from=date_from,
        date_to=date_to,
        activity_types=types,
        keywords=list(dict.fromkeys(words))[:10],
    )
    if last is None or not re.search(r"그\s*중|중에|거기서|이어서|말고", text):
        return found
    return SearchConditions(
        date_from=found.date_from or last.date_from,
        date_to=found.date_to or last.date_to,
        activity_types=found.activity_types or last.activity_types,
        tags=last.tags,
        keywords=list(dict.fromkeys([*last.keywords, *found.keywords]))[:10],
    )


# --- 앞에서 저장한 기록 고치기 ---

_LENGTH_OF_TIME = re.compile(r"\d+\s*시간(?:\s*(?:\d+\s*분|반))?|한\s*시간(?:\s*반)?|\d+\s*분")
_PLACE_NAME = re.compile(r"[가-힣]*(?:공원|골목|동네|놀이터|바다|천변|운동장)")
_FIX = re.compile(r"아니|말고|정정|아까|그거")
_UNKNOWN = re.compile(r"모르겠|몰라|글쎄|기억\s*안|기억이?\s*안")


def find_updates(text: str, context: RecordContext) -> list[SlotUpdate]:
    """가짜 AI용. 지금 이야기하고 있는 기록의 칸을 낱말 규칙으로 채운다."""
    asked, found = context.open_question or "", []
    live = [topic for topic in context.topics if not topic.earlier]
    walk = next((t for t in [*live, *context.topics] if t.kind == "walk"), None)
    plan = next((t for t in [*live, *context.topics] if t.kind == "schedule"), None)
    undated = next((t for t in context.topics if t.kind == "undated_schedule"), None)

    def add(topic: Topic, slot: SlotName, value: str | None) -> None:
        found.append(SlotUpdate(topic=topic.number, slot=slot, value=value))

    if asked and _UNKNOWN.search(text) and live:
        add(live[0], (live[0].missing or ["detail"])[0], None)
        return found
    is_new = "산책했" in text and not _FIX.search(text)
    lengths = _LENGTH_OF_TIME.findall(text)
    if walk and lengths and not is_new and ("얼마나" in asked or _FIX.search(text)):
        add(walk, "duration", lengths[-1])
    places = _PLACE_NAME.findall(text)
    if walk and places and not is_new and ("어디로" in asked or _FIX.search(text)):
        add(walk, "place", places[-1])
    if walk and "어제" in text and re.search(r"그거|아까", text):
        add(walk, "date", (context.today - timedelta(days=1)).isoformat())
    times = [] if lengths else find_times(text)
    can_fill = plan and ("time" in plan.missing or _FIX.search(text))
    if can_fill and times and ("몇 시" in asked or "병원" in text or _FIX.search(text)):
        at = times[-1]
        hour = at.hour + 12 if at.hour < 8 else at.hour
        add(plan, "time", f"{hour:02}:{at.minute:02}")
    weight = next((t for t in live if t.kind == "weight"), None)
    if weight and (value := re.fullmatch(r"아\s*(\d+(?:\.\d+)?)(?:야|이야|kg)?", text.strip())):
        add(weight, "weight", value[1])
    if undated and (day := find_date(text, context.today, future=True)):
        add(undated, "date", day.isoformat())
    return found


_TAKES_BACK = re.compile(r"착각|취소(?:됐|해|할)|안\s*가도|지워\s*줘|없던\s*일")


def find_removes(text: str, context: RecordContext) -> list[int]:
    if not _TAKES_BACK.search(text) or re.search(r"예약했", text):
        return []
    undated = [topic for topic in context.topics if topic.kind == "undated_schedule"]
    live = undated or [topic for topic in context.topics if not topic.earlier]
    return [live[0].number] if live else []
