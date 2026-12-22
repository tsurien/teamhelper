"""글에 나온 다른 이름이 등록된 반려동물인지 기억한다.

보호자의 답은 챗봇 답변의 result.pet_names에 남긴다. 그래서 새 대화에서도 다시 묻지 않고,
대화를 지우면 그 대화에서 답한 내용도 함께 지워진다.
"""

import re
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
