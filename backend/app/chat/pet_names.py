"""글에 나온 다른 이름이 등록된 반려동물인지 기억한다.

보호자의 답은 챗봇 답변의 result.pet_names에 남긴다. 그래서 새 대화에서도 다시 묻지 않고,
대화를 지우면 그 대화에서 답한 내용도 함께 지워진다.
"""

import re
from collections.abc import Iterable
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.chat.models import Conversation, Message

# asked: 물었지만 답을 받지 못했다. 같은 대화에서는 다시 묻지 않는다.
NameStatus = Literal["mine", "other", "asked"]


def name_key(name: str) -> str:
    """ "콩이"와 "콩"처럼 부르는 말만 다른 이름을 같게 본다."""
    joined = "".join(name.split())
    return joined.removesuffix("이") or joined


def is_same_name(name: str, pet_name: str) -> bool:
    """ "플이", "트러플이"처럼 줄이거나 늘여 부른 이름은 등록된 이름으로 본다."""
    called, registered = name_key(name), name_key(pet_name)
    return called in registered or registered in called


def load_names(session: Session, conversation: Conversation) -> dict[str, NameStatus]:
    rows = session.execute(
        select(Message.conversation_id, Message.result["pet_names"])
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(Conversation.pet_id == conversation.pet_id, Message.result.has_key("pet_names"))
        .order_by(Message.created_at, Message.id)
    )
    names: dict[str, NameStatus] = {}
    for conversation_id, found in rows:
        for name, status in found.items():
            if status != "asked" or conversation_id == conversation.id:
                names[name] = status
    return names


# 흔한 이름. AI가 이름을 빠뜨렸을 때 한 번 더 확인하는 데만 쓴다.
_COMMON_NAMES = (
    "초코|코코|콩이|보리|두부|몽이|해피|까미|뽀삐|루이|쿠키|모카|호두|감자|망고|라떼|토리|뭉치|"
    "복실이|쫑이|레오|탄이|순이|단추|만두|초롱이|둥이|몽실이|바둑이|메리|찰리|맥스|벨라|루나|나비"
)
_PARTICLE = r"(?:이랑|랑|이가|이는|이를|이도|하고|와|과|가|는|은|를|을|도|한테|의)?"
# 동물이 한 일로 보이는 말이 뒤따를 때만 이름으로 본다. "쿠키를 샀어"는 음식이다.
_DID = r"(?=[^.!?\n]{0,20}(?:산책|데려|데리고|놀|뛰|갔|왔|다녀|미용|병원|몸무게|kg|키로|킬로|잤|기침|토했))"
_NOT_FOOD = r"(?![^.!?\n]{0,10}(?:먹|마[시셨]|샀|사[ 줬]|구[웠운]|간식|맛|케이크|우유))"
_OWN_WORD = re.compile(r"우리\s*(?:강아지|고양이|애기|아기|아이|애)|댕댕이|멍멍이|냥이")
_SOMEONES = r"(?<!친구 )(?<!친구네 )(?<!이웃 )(?<!옆집 )(?<!윗집 )(?<!강아지 )(?<!고양이 )(?<!네 )"


def find_missed_name(text: str, pet_name: str, known: Iterable[str]) -> str | None:
    """등록된 아이를 말하지 않은 글에서 흔한 이름이나 전에 나온 이름을 찾는다."""
    if "".join(pet_name.split()) in "".join(text.split()) or _OWN_WORD.search(text):
        return None
    # 한 글자로 줄인 이름은 "별 보러"처럼 다른 말과 겹치므로 "별이"로만 찾는다.
    seen = [re.escape(name if len(name) > 1 else f"{name}이") for name in known]
    names = "|".join([*seen, _COMMON_NAMES])
    pattern = (
        rf"(?<![가-힣A-Za-z]){_SOMEONES}({names}){_PARTICLE}(?![가-힣A-Za-z]){_NOT_FOOD}{_DID}"
    )
    for match in re.finditer(pattern, text):
        if not is_same_name(match[1], pet_name):
            return match[1]
    return None


def told_name(text: str, pet_name: str) -> tuple[str, NameStatus] | None:
    """ "초코는 트러플이야", "초코는 트러플 아니야"처럼 이름을 알려 주는 말."""
    match = re.fullmatch(
        rf"\s*(?P<name>[가-힣A-Za-z]+?)(?:은|는|이|가|도)\s*(?:우리\s*)?{re.escape(pet_name)}"
        r"(?P<no>[이가]?\s*아니)?(?:이야|이에요|예요|야|에요|입니다|맞아요?|요)?[\s.!]*",
        text,
    )
    if match is None or is_same_name(match["name"], pet_name):
        return None
    return match["name"], "other" if match["no"] else "mine"
