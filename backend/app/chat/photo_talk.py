"""사진을 알아보고 말을 건넨다. 활동은 보호자가 그렇다고 답할 때만 저장한다 (NFR-016).

- 한마디는 사진을 검수하며 함께 받은 문장이다. AI를 더 부르지 않는다.
- 장면이 밖·병원·미용실로 분명할 때만 묻는다. 틀려도 "아니에요" 한 번이면 끝난다.
- 추정값은 사진을 저장할 때 지운다. 대화에는 건넨 말만 남는다.
"""

import uuid
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai import guard
from app.chat import cards, tone, warmth
from app.chat.models import Conversation, Message
from app.chat.schemas import Card, CardAction
from app.core.config import get_settings
from app.feed.models import FeedPost

_KINDS = {"outdoor": "walk", "clinic": "vet", "salon": "grooming"}
_QUESTIONS = {
    "walk": ("산책하면서 찍은 사진이에요?", "네, 산책했어요"),
    "vet": ("병원 다녀오신 거예요?", "네, 병원 다녀왔어요"),
    "grooming": ("미용하고 온 거예요?", "네, 미용했어요"),
}
_NAMES = {"walk": "산책", "vet": "병원", "grooming": "미용"}
_SAME = timedelta(hours=3)


def remark(seen: Sequence[dict[str, Any]], text: str) -> str | None:
    """가장 분명한 사진을 보고 한마디. 아픈 이야기와 함께 보냈으면 말하지 않는다."""
    if tone.sounds_hurt(text) or guard.is_attack(text):
        return None
    clear = [row for row in seen if row.get("confidence", 0) >= _threshold()]
    for row in sorted(clear, key=lambda row: row["confidence"], reverse=True):
        if warmth.is_safe_remark(row.get("remark")):
            return row["remark"]
    return None


def ask(
    session: Session,
    conversation: Conversation,
    posts: Sequence[FeedPost],
    seen: Sequence[dict[str, Any]],
    text: str,
    now: datetime,
) -> Card | None:
    if conversation.state != "idle" or not posts or tone.sounds_hurt(text):
        return None
    scenes = Counter(row.get("scene") for row in seen if row.get("confidence", 0) >= _threshold())
    scene, count = scenes.most_common(1)[0] if scenes else (None, 0)
    kind = _KINDS.get(scene)
    if kind is None or count * 2 <= len(seen):  # 사진 대부분이 같은 장면일 때만 묻는다.
        return None

    earlier = session.scalar(
        select(Activity)
        .join(Message, Message.id == Activity.source_message_id)
        .where(
            Message.conversation_id == conversation.id,
            Activity.activity_type == kind,
            Activity.occurred_on == posts[0].activity_date,
            Activity.posted_at > now - _SAME,
        )
        .order_by(Activity.posted_at.desc())
        .limit(1)
    )
    question, yes = _QUESTIONS[kind]
    if earlier:
        question, yes = f"아까 말씀하신 {_NAMES[kind]} 때 사진이에요?", "네, 맞아요"
    token = uuid.uuid4().hex[-12:]
    actions = [
        CardAction(id=f"yes.{token}", label=yes),
        CardAction(id=f"cancel.{token}", label="아니에요"),
    ]
    conversation.state = "awaiting_clarification"
    conversation.pending_payload = {
        "type": "photo",
        "fields": {
            "kind": kind,
            "post_ids": [str(post.id) for post in posts],
            "day": posts[0].activity_date.isoformat(),
            "activity_id": str(earlier.id) if earlier else None,
        },
        "missing": ["answer"],
        "question": question,
        "actions": {action.id: action.label for action in actions},
        "source_message_id": str(posts[0].source_message_id),
    }
    return cards.ask_photo(question, actions)


def _threshold() -> float:
    return get_settings().photo_confidence_threshold
