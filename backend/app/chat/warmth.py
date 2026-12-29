"""일상 이야기를 AI가 한 문장으로 다정하게 받아준다. 쓰지 못하면 tone.py의 정해진 문장을 쓴다.

- 산책, 미용, 일상, 몸무게, 일정처럼 밝은 기록에만 쓴다. 증상, 병원, 투약, 경고, 질문의 답은 정해진 문구이다.
- AI의 문장은 보여 주기 전에 규칙으로 검사한다. 보호자가 말하지 않은 숫자나 장소, 건강 판단이 있으면 버린다.
- 기록은 이미 정해진 뒤이다. 실패해도 저장에는 영향이 없다.
"""

import re
from collections.abc import Sequence

from app.ai import guard
from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.interfaces import ReplyWriter
from app.chat import recall, tone

_BRIGHT = {"walk", "grooming", "other", "weight", "schedule", "updated"}
_ENDS = re.compile(r"[요죠네][.!~]*$")
_BANNED = re.compile(
    r"건강(?:하|해|에)|괜찮|정상|진단|치료|처방|병원|증상|약\s|약을|나을|다행|위험|안전|살이?\s*(?:쪘|빠)|"
    r"비만|적정|이상\s*없|저장|기록|남겨|추가했|등록|알림|사랑해|AI|제가\s*(?:봤|함께)"
)
_WEATHER = re.compile(
    r"날씨|햇살|햇볕|눈이|눈길|첫눈|비가|빗속|바람|단풍|벚꽃|춥|추운|더운|더위|추위"
)
_LENGTH = (6, 70)


def write(
    writer: ReplyWriter, kinds: Sequence[str], text: str, recent: Sequence[str], pet_name: str
) -> str | None:
    """받아주는 한 문장. AI를 쓰면 안 되는 이야기이거나 검사에 걸리면 None."""
    if not kinds or not set(kinds) <= _BRIGHT or tone.sounds_hurt(text):
        return None
    if any(guard.is_attack(said) for said in (text, *recent)):
        return None
    if any(tone.sounds_hurt(said) for said in recent):  # 아픈 이야기 바로 뒤에는 들뜨지 않는다.
        return None
    try:
        line = writer.write(text, recent, pet_name)
    except (AiTimeoutError, AiUnavailableError):
        return None
    line = " ".join((line or "").split())
    return line if is_safe(line, [text, *recent]) else None


def is_safe(line: str, said: Sequence[str]) -> bool:
    known = " ".join(said)
    if not _LENGTH[0] <= len(line) <= _LENGTH[1] or "?" in line or not _ENDS.search(line):
        return False
    if _BANNED.search(line):
        return False
    if not set(re.findall(r"\d+", line)) <= set(re.findall(r"\d+", known)):
        return False
    if any(word not in known for word in _WEATHER.findall(line)):
        return False
    return all(place in known for place in recall.places(line))
