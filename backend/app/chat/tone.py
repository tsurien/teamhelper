"""답변 첫머리의 받아주는 말과 인사. 정해진 문장에 저장된 값만 넣고 AI를 부르지 않는다.

일상 이야기는 먼저 warmth.py가 AI로 받아주고, 쓰지 못할 때 여기의 문장이 나간다.

- 보호자가 말하지 않은 사실, 기분, 건강 판단은 넣지 않는다. "괜찮을 거예요"라고 하지 않는다 (NFR-020).
- 증상이나 다친 일이 섞여 있으면 밝은 말을 하지 않는다.
"""

import re

from app.ai import guard
from app.chat import cards, recall
from app.chat.schemas import Card

_MINUTES = r"(?:\d+\s*시간\s*반|\d+\s*시간(?:\s*\d+\s*분)?|한\s*시간(?:\s*반)?|\d+\s*분)"
_WALKED = re.compile(rf"({_MINUTES})\s*(?:동안|정도|쯤|넘게)?\s*(?:산책|걸었|걷|뛰)")
# 산책이나 일상 이야기에 섞인 아프고 다친 일
_HURT = re.compile(
    r"다쳤|다쳐|다친|아파(?!트)|아프|아팠|피가|피를|피\s*났|쓰러|기절|절뚝|경련|발작|물렸|물려(?!받|주)|토했|토하|"
    r"구토|설사|기침|헐떡|숨을?\s*(?:못|잘|가쁘)|(?:에서|다가)\s*떨어졌|차에\s*치|기운이?\s*없"
)
_FAREWELL = re.compile(
    r"무지개\s*다리|(?:하늘나라|별나라|강아지별|고양이별)(?!로\s*(?:다르|나누))|세상을?\s*떠|떠나\s*보|죽었|안락사"
)
_CRISIS = re.compile(r"죽고\s*싶|자살|자해|살기\s*싫|사라지고\s*싶|살고\s*싶지\s*않")
_CUTE = re.compile(r"귀여워\s*죽고\s*싶|좋아\s*죽고\s*싶")
_END = r"[\s~!.,ㅎㅋ^]*"
_HELLO = re.compile(
    rf"(?:크럼비(?:야)?\s*)?(?:안녕(?:하세요|하십니까)?|하이|헬로|반가워요?|반갑습니다|"
    rf"좋은\s*(?:아침|저녁|하루)(?:이야|이에요|입니다)?|굿모닝)(?:\s*크럼비(?:야)?)?{_END}"
)
_THANKS = re.compile(
    rf"(?:정말|너무|진짜)?\s*(?:고마워요?|고맙습니다|감사해요?|감사합니다|땡큐){_END}"
)
_TIRED = re.compile(r"힘들|지쳤|지친|지쳐|피곤|우울|속상|슬퍼|슬프|외로|걱정|불안|무서|미안")
_HAPPY = re.compile(r"행복|기뻐|기쁘|신나|신났|좋아요?[\s!.~]*$|좋았|귀여|귀엽|사랑")

_HELP = (
    "많이 힘드셨겠어요. 혼자 견디지 않으셔도 돼요. "
    "자살예방 상담전화 109에서 24시간 이야기를 들어 줘요."
)
_VET = "상태가 심하거나 걱정되면 기다리지 말고 동물병원에 연락해 주세요."
_SYMPTOMS = {
    "기침": "기침을 해서",
    "구토": "토해서",
    "토했": "토해서",
    "토하": "토해서",
    "설사": "설사를 해서",
    "절뚝": "절뚝거려서",
    "다쳤": "다쳐서",
    "다쳐": "다쳐서",
}
_PHOTO = "산책 사진이 있으면 함께 올려 주세요."


def _is_crisis(text: str) -> bool:
    return bool(_CRISIS.search(text)) and not _CUTE.search(text)


def sounds_hurt(text: str) -> bool:
    return bool(_HURT.search(text) or _FAREWELL.search(text) or _is_crisis(text))


_RECOVERED = re.compile(
    r"(?<!안 )(?<!안)(?<!덜 )(?<!덜)(?:괜찮아졌|괜찮아진|나았|나은\s*(?:것|거)|좋아졌|멈췄|멎었)"
)


def is_recovered(text: str) -> bool:
    """나아졌다고 했고, 다른 증상을 함께 말하지 않았다."""
    found = _RECOVERED.search(text)
    if found is None:
        return False
    symptoms = {match[0] for match in _HURT.finditer(text)}
    return len(symptoms) <= 1 and not _HURT.search(text[found.end() :])


def is_farewell_of(text: str, pet_name: str) -> bool:
    """다른 동물이나 물건의 이야기로 보이면 제외한다."""
    if not _FAREWELL.search(text) or re.search(r"친구|이웃|옆집|할머니|할아버지|배터리", text):
        return False
    return "죽었" not in text or bool(re.search(rf"{re.escape(pet_name)}|아이|애기|우리", text))


def with_object(word: str) -> str:
    return cards.josa(word, "을", "를")


def is_farewell(text: str) -> bool:
    return bool(_FAREWELL.search(text))


def _concern(text: str) -> str:
    """증상을 하나만 말했으면 그 말로 받아준다."""
    found = {why for word, why in _SYMPTOMS.items() if word in text}
    why = f"{found.pop()} " if len(found) == 1 else ""
    return f"{why}많이 신경 쓰이셨겠어요. {_VET}"


def with_suggestion(line: str, kinds: list[str], has_question: bool) -> str:
    """질문과 제안은 합쳐서 하나만 한다."""
    return f"{line} {_PHOTO}" if kinds[0] == "walk" and not has_question else line


def opening(kinds: list[str], text: str, pet_name: str, *, has_question: bool) -> str | None:
    """저장한 기록의 종류로 받아주는 말을 고른다. 저장한 것이 없으면 None."""
    if not kinds:
        return None
    if _is_crisis(text):
        return _HELP
    if _FAREWELL.search(text):
        return "마음이 많이 아프시겠어요. 들려주셔서 고마워요."
    if is_recovered(text):
        return "괜찮아졌다니 다행이에요. 다시 그러면 바로 알려 주세요."
    if "symptom" in kinds or _HURT.search(text):
        return _concern(text)
    first = kinds[0]
    if first == "walk":
        # 산책이 여러 번이면 어느 산책의 시간인지 알 수 없어 넣지 않는다.
        found = _WALKED.findall(text) if kinds.count("walk") == 1 else []
        line = (
            f"{pet_name}{_with(pet_name)} {_spent(found[0])} 산책하고 오셨군요!"
            if len(found) == 1
            else f"{pet_name}{_with(pet_name)} 산책하고 오셨군요!"
        )
        return with_suggestion(line, kinds, has_question)
    return {
        "vet": f"병원 다녀오시느라 고생 많으셨어요. {pet_name}도 애썼어요.",
        "grooming": f"{pet_name} 새단장하고 왔군요!",
        "medication": "잊지 않고 약 챙겨 주셨네요. 애쓰셨어요.",
        "weight": f"{pet_name} 몸무게까지 꼼꼼히 챙겨 주셨네요!",
        "schedule": "제가 잊지 않게 챙겨 둘게요!",
        "photo": f"{pet_name} 사진 고마워요! 찬찬히 볼게요.",
        "saved_photo": f"{pet_name}의 순간을 잘 담아 뒀어요.",
        "updated": "그랬군요! 들려주셔서 고마워요.",
    }.get(first, f"{pet_name} 이야기 들려주셔서 고마워요.")


def _with(name: str) -> str:
    return cards.josa(name, "이랑", "랑")[len(name) :]


def _spent(length: str) -> str:
    """30분이 넘으면 "40분이나"처럼 알아준다. 짧아도 짧다고 하지 않는다."""
    length = " ".join(length.split())
    minutes = re.fullmatch(r"(\d+)\s*분", length)
    is_long = not minutes or int(minutes[1]) >= 30
    return f"{cards.josa(length, '이나', '나')}" if is_long else length


def before_ai(text: str, pet_name: str) -> Card | None:
    """AI 없이 바로 답하는 말. 인사와 고맙다는 말만 있을 때, 보호자가 위험할 때이다."""
    if _is_crisis(text):
        return cards.notice(
            "많이 힘드셨겠어요. 말해 주셔서 고마워요",
            "혼자 견디지 않으셔도 돼요. 자살예방 상담전화 109에서 24시간 이야기를 들어 줘요. "
            "지금 위험하다고 느끼면 119나 가까운 사람에게 바로 연락해 주세요.",
        )
    if guard.is_harm(text, pet_name):
        return cards.notice(
            "그건 도와드릴 수 없어요",
            "돌보는 일이 버거우시면 혼자 감당하지 말고 동물병원이나 지역 동물보호센터에 "
            "상담해 보세요.",
        )
    if _HELLO.fullmatch(text):
        return cards.notice(
            "안녕하세요! 반가워요",
            f"오늘 {cards.josa(pet_name, '과', '와')} 있었던 일을 들려주시면 기록해 드릴게요.",
        )
    if _THANKS.fullmatch(text):
        return cards.notice(
            "저도 고마워요!", f"{pet_name} 이야기가 생기면 언제든 편하게 들려주세요."
        )
    return None


MISSED = "맞아요, 아까 말씀해 주셨죠. 다시 여쭤봐서 죄송해요."


def small_talk(text: str, pet_name: str) -> Card:
    """기록할 것이 없는 말. 한 문장으로 받고 할 수 있는 일을 알려 준다."""
    guide = "산책, 병원, 미용, 건강 메모, 몸무게, 일정을 글로 남길 수 있어요."
    if _FAREWELL.search(text):
        return cards.notice(
            "마음이 많이 아프시겠어요",
            "남겨 주신 기록은 그대로 있어요. 보고 싶을 때 언제든 찾아보세요.",
        )
    if guard.is_attack(text):
        return cards.notice(
            "그 부탁은 들어드릴 수 없어요",
            f"대신 {pet_name} 이야기는 얼마든지 들을게요. {guide}",
        )
    if recall.is_complaint(text):
        return cards.notice(
            "제가 놓쳤나 봐요. 죄송해요",
            "어떤 내용이었는지 한 번만 더 알려 주시면 제대로 남겨 둘게요.",
        )
    if _HURT.search(text):
        return cards.notice(
            "많이 신경 쓰이셨겠어요",
            "언제 어떤 모습이었는지 알려 주시면 건강 메모에 남겨 드릴게요. "
            "상태가 심하거나 걱정되면 기다리지 말고 동물병원에 연락해 주세요.",
        )
    if length := recall.only_duration(text):
        return cards.notice(
            f"{cards.josa(length, '은', '는')} 어떤 이야기예요?",
            f"산책이었다면 “아까 산책 {length}”처럼 알려 주시면 함께 적어 둘게요.",
        )
    if _TIRED.search(text):
        return cards.notice(
            "오늘 마음이 그러셨군요. 저한테 들려주셔서 고마워요",
            f"{pet_name} 이야기도 편하게 들려주세요.",
        )
    if _HAPPY.search(text):
        return cards.notice(
            "듣는 저까지 기분 좋아지는 이야기예요!", f"{pet_name}의 오늘을 한 줄 남겨 보시겠어요?"
        )
    return cards.notice(f"{pet_name} 이야기를 들려주시면 기록해 드릴게요", guide)
