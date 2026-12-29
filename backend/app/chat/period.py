""" "일주일 동안"처럼 말한 기간의 마지막 날. AI가 종료일을 빠뜨리면 반복이 끝없이 이어지므로 규칙으로 채운다."""

import re
from calendar import monthrange
from datetime import date, timedelta

_NUMBERS = {
    "하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "열흘": 10, "보름": 15,
    "일주일": 7, "이주일": 14, "삼주": 21,
}  # fmt: skip
_MONTHS = {"한": 1, "두": 2, "세": 3, "석": 3, "네": 4, "넉": 4}
_PERIOD = re.compile(
    rf"(?:(?P<word>{'|'.join(_NUMBERS)})|(?P<days>\d+)\s*일|(?P<weeks>\d+)\s*주일?|"
    r"(?P<months>\d+)\s*(?:개월|달)|(?P<month_word>한|두|세|석|네|넉)\s*달)\s*"
    r"(?:동안|간(?![가-힣])|치(?![가-힣])|분(?![가-힣]))"
)
# "3일 동안 기침했어"는 지난 일이다.
_PAST = re.compile(r"[았었였했왔갔](?:어|다|고|는데|음|지|네|습니다)")


def last_day(text: str, starts_on: date) -> date | None:
    """앞으로의 기간을 하나만 말했을 때만 마지막 날을 준다."""
    found = []
    for match in _PERIOD.finditer(text):
        rest = re.split(r"[.!?\n,]", text[match.end() :], maxsplit=1)[0]
        # "5일치 약 받아왔어"는 받은 것이 지난 일이고 먹이는 것은 앞으로이다.
        if match[0].endswith(("치", "분")) or not _PAST.search(rest):
            found.append(match)
    if len(found) != 1:
        return None
    match = found[0]
    if months := match["months"] or _MONTHS.get(match["month_word"] or ""):
        return _add_months(starts_on, int(months)) - timedelta(days=1)
    days = _NUMBERS.get(match["word"] or "") or int(match["days"] or 0)
    days = days or int(match["weeks"] or 0) * 7
    return starts_on + timedelta(days=days - 1) if days else None


def _add_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, monthrange(year, month + 1)[1]))
