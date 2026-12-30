"""일상 이야기를 AI가 앞의 대화에 이어 다정하게 받아준다. 쓰지 못하면 tone.py의 정해진 문장을 쓴다.

가드레일은 두 단계이다.
- 단단하게: 증상, 병원, 투약, 위험 음식, 질병 답변, 떠나보낸 이야기, 위기, 공격은 AI를 부르지 않는다.
- 느슨하게: 산책, 사진, 일상, 잡담은 AI가 말한다. 짐작이나 가벼운 질문도 괜찮다. 틀리면 보호자가 고쳐 말하고
  대화가 이어진다. 다만 건강 판단, 지어낸 숫자와 장소, 하지 않은 일을 했다는 말은 버린다.
"""

import re
from collections.abc import Sequence

from app.ai import guard
from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.interfaces import ReplyWriter
from app.chat import recall, tone

_BRIGHT = {"walk", "grooming", "other", "schedule", "updated"}
_ENDS = re.compile(r"[요죠네][.!?~]*$")
_BANNED = re.compile(
    r"건강(?:하|해|에)|괜찮(?:을|은\s*거)|정상|진단|치료|처방|증상|약\s|약을|나을|위험|안전|살이?\s*(?:좀|조금|많이|꽤)?\s*(?:쪘|찐|빠)|"
    r"비만|뚱뚱|말랐|적정|이상\s*없|저장|기록(?:했|해\s*뒀|해\s*둘)|적어\s*[뒀둘]|남겨\s*[뒀둘]|추가했|등록했|지웠|삭제|"
    r"알림|알려\s*드릴게|사랑해|AI"
)
_WEATHER = re.compile(r"햇살|햇볕|눈이|눈길|첫눈|비가|빗속|바람|단풍|벚꽃|춥|추운|더운|더위|추위")
_DAY_PART = re.compile(r"아침|점심|오후|저녁|어제|그저께")
_NEAR = {"옆", "곁", "품", "집", "앞", "뒤", "안", "밖"}  # 이름이 아닌 자리
_RECORD_LENGTH, _TALK_LENGTH = (4, 70), (4, 120)


def write(
    writer: ReplyWriter,
    kinds: Sequence[str],
    text: str,
    turns: Sequence[str],
    pet_name: str,
    *,
    is_talk: bool = False,
    saved: Sequence[str] = (),
) -> str | None:
    """AI를 쓰면 안 되는 이야기이거나 검사에 걸리면 None."""
    if not is_talk and (not kinds or not set(kinds) <= _BRIGHT):
        return None
    if tone.sounds_hurt(text) or guard.is_attack(text) or (is_talk and recall.is_complaint(text)):
        return None
    said = [turn for turn in turns if turn.startswith("보호자:")]
    if any(guard.is_attack(turn) for turn in said):
        return None
    if said and tone.sounds_hurt(said[-1]):  # 아픈 이야기 바로 뒤에는 들뜨지 않는다.
        return None
    try:
        line = writer.write(text, turns, pet_name, saved=[] if is_talk else saved)
    except (AiTimeoutError, AiUnavailableError):
        return None
    line = " ".join((line or "").split())
    if not is_talk and _mixes_records(line, " ".join([text, *saved])):
        return None
    return line if is_safe(line, [text, *turns], is_talk=is_talk) else None


def _mixes_records(line: str, now: str) -> bool:
    """저녁 산책에 적은 30분을 아침 산책 것이기도 하다고 말하는지 본다 (2026-12-30 실제 AI에서 나온 말)."""
    if "각각" in line and "각각" not in now:
        return True
    parts = set(_DAY_PART.findall(line)) - set(_DAY_PART.findall(now))
    return bool(parts and re.search(r"\d", line))


def is_safe(line: str, said: Sequence[str], *, is_talk: bool = False) -> bool:
    known = " ".join(said)
    shortest, longest = _TALK_LENGTH if is_talk else _RECORD_LENGTH
    if not shortest <= len(line) <= longest or not _ENDS.search(line):
        return False
    if line.count("?") > int(is_talk) or _BANNED.search(line):
        return False
    return is_grounded(line, known)


def is_grounded(line: str, known: str) -> bool:
    """알고 있는 숫자, 장소, 날씨만 말하고, 건강 판단과 하지 않은 일을 말하지 않는다."""
    if not _ENDS.search(line) or _BANNED.search(line):
        return False
    if not set(re.findall(r"\d+", line)) <= set(re.findall(r"\d+", known)):
        return False
    if any(word not in known for word in _WEATHER.findall(line)):
        return False
    return all(place in known for place in recall.places(line) - _NEAR)


def is_safe_remark(line: str | None) -> bool:
    """사진을 보고 한 말. 본 것을 말하는 것이므로 장소와 날씨는 괜찮고, 몸과 건강 이야기는 안 된다."""
    if not line or not 4 <= len(line) <= 70 or not _ENDS.search(line) or "?" in line:
        return False
    return not (
        _BANNED.search(line) or tone.sounds_hurt(line) or re.search(r"\d|병원|아기|사람", line)
    )
