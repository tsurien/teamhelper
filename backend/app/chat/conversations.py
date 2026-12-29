"""지난 대화 목록, 상세, 삭제 (API-021~023)."""

import uuid
from datetime import datetime

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.auth.models import User
from app.chat import schemas
from app.chat.models import Conversation, PhotoSearchState
from app.chat.service import owned_conversation
from app.core.pagination import decode_cursor, split_page
from app.core.schemas import CursorQuery, Page, SearchConditions
from app.feed.models import FeedPost


def list_conversations(
    session: Session, user: User, page: CursorQuery
) -> Page[schemas.Conversation]:
    """마지막 메시지 최신순. 메시지가 한 번도 없는 대화는 뺀다."""
    query = select(Conversation).where(
        Conversation.user_id == user.id, Conversation.last_message_at.is_not(None)
    )
    if page.cursor:
        position = decode_cursor(page.cursor, datetime.fromisoformat)
        query = query.where(tuple_(Conversation.last_message_at, Conversation.id) < position)
    rows = session.scalars(
        query.order_by(Conversation.last_message_at.desc(), Conversation.id.desc()).limit(
            page.limit + 1
        )
    ).all()
    shown, next_cursor = split_page(
        rows, page.limit, lambda row: (row.last_message_at.isoformat(), row.id)
    )
    items = [schemas.Conversation.model_validate(row, from_attributes=True) for row in shown]
    return Page[schemas.Conversation](items=items, next_cursor=next_cursor)


def read_conversation(
    session: Session, user: User, conversation_id: uuid.UUID
) -> schemas.ConversationDetail:
    row = owned_conversation(session, user, conversation_id)
    search = session.get(PhotoSearchState, row.id)
    post_ids: list[uuid.UUID] = []
    if search:
        alive = set(
            session.scalars(select(FeedPost.id).where(FeedPost.id.in_(search.result_post_ids)))
        )
        post_ids = [post_id for post_id in search.result_post_ids if post_id in alive]
    summary = schemas.Conversation.model_validate(row, from_attributes=True)
    return schemas.ConversationDetail(
        **summary.model_dump(),
        search_conditions=SearchConditions.model_validate(search.conditions) if search else None,
        search_post_ids=post_ids,
    )


def delete_conversation(session: Session, user: User, conversation_id: uuid.UUID) -> None:
    """메시지와 검색 조건만 지운다. 대화로 저장한 기록은 모두 남는다."""
    session.delete(owned_conversation(session, user, conversation_id, lock=True))
    session.commit()
