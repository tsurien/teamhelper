"""대화 시작, 메시지 조회, 메시지 보내기."""

import uuid
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, tuple_
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai import guard
from app.ai.interfaces import AiServices
from app.auth.models import User
from app.chat import cards, dialogue, greeting, schemas, tone, warmth
from app.chat.models import Conversation, Message, MessageAttachment
from app.chat.recorder import Recorded, Recorder
from app.chat.replies import add_reply
from app.core.errors import ApiError
from app.core.pagination import decode_cursor, encode_cursor
from app.core.schemas import CursorQuery, Page
from app.feed import uploads
from app.feed.models import FeedPost, Photo, UploadBatch
from app.health.models import HealthNote, MedicalVisit, TempDocument, WeightMeasurement
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence

MESSAGES_PER_MINUTE = 20
MESSAGES_PER_DAY = 300  # AI 비용을 지키는 잠정값
_TITLE_LENGTH = 60

_CARD_TARGETS = {
    "activity": Activity,
    "feed_post": FeedPost,
    "photo": Photo,
    "weight": WeightMeasurement,
    "health_note": HealthNote,
    "medical_visit": MedicalVisit,
    "medical_document": TempDocument,
    "schedule": Schedule,
    "occurrence": ScheduleOccurrence,
}


def create_conversation(session: Session, user: User) -> schemas.Conversation:
    pet_id = session.scalar(select(Pet.id).where(Pet.user_id == user.id))
    if pet_id is None:
        raise ApiError("pet_required")
    conversation = Conversation(user_id=user.id, pet_id=pet_id, created_by=user.id)
    session.add(conversation)
    session.commit()
    return schemas.Conversation.model_validate(conversation, from_attributes=True)


def owned_conversation(
    session: Session, user: User, conversation_id: uuid.UUID, *, lock: bool = False
) -> Conversation:
    query = select(Conversation).where(
        Conversation.id == conversation_id, Conversation.user_id == user.id
    )
    if lock:  # 같은 대화에 동시에 보낸 메시지를 차례로 처리한다.
        query = query.with_for_update().execution_options(populate_existing=True)
    conversation = session.scalar(query)
    if conversation is None:
        raise ApiError("not_found")
    return conversation


# --- 조회 ---


def list_messages(
    session: Session, user: User, conversation_id: uuid.UUID, page: CursorQuery
) -> Page[schemas.Message]:
    owned_conversation(session, user, conversation_id)
    query = select(Message).where(Message.conversation_id == conversation_id)
    if page.cursor:
        position = decode_cursor(page.cursor, datetime.fromisoformat)
        query = query.where(tuple_(Message.created_at, Message.id) < position)
    rows = session.scalars(
        query.order_by(Message.created_at.desc(), Message.id.desc()).limit(page.limit + 1)
    ).all()
    shown = rows[: page.limit]
    has_more = len(rows) > page.limit
    return Page[schemas.Message](
        items=_to_schemas(session, shown),
        next_cursor=encode_cursor(shown[-1].created_at.isoformat(), shown[-1].id)
        if has_more
        else None,
    )


def _to_schemas(session: Session, rows: Sequence[Message]) -> list[schemas.Message]:
    ids = [row.id for row in rows]
    photo_ids: dict[uuid.UUID, list[uuid.UUID]] = {}
    for message_id, photo_id in session.execute(
        select(MessageAttachment.message_id, MessageAttachment.photo_id)
        .join(Photo, Photo.id == MessageAttachment.photo_id)
        .where(MessageAttachment.message_id.in_(ids))
        .order_by(Photo.batch_position)
    ):
        photo_ids.setdefault(message_id, []).append(photo_id)
    uploads = {
        row.message_id: row.id
        for row in session.execute(
            select(UploadBatch.message_id, UploadBatch.id).where(UploadBatch.message_id.in_(ids))
        )
    }

    messages = []
    for row in rows:
        result = row.result or {}
        messages.append(
            schemas.Message(
                id=row.id,
                role=row.role,
                content=row.content,
                input_source=row.input_source,
                photo_upload_id=uploads.get(row.id),
                photo_ids=photo_ids.get(row.id, []),
                opening=result.get("opening"),
                cards=result.get("cards", []),
                sources=result.get("sources", []),
                created_at=row.created_at,
            )
        )
    _mark_deleted_targets(session, [card for message in messages for card in message.cards])
    return messages


def _mark_deleted_targets(session: Session, cards: Iterable[schemas.Card]) -> None:
    """카드에는 기록 ID만 있으므로, 그 기록이 나중에 지워졌는지 조회할 때 확인한다."""
    by_type: dict[str, list[schemas.Card]] = {}
    for card in cards:
        if card.target:
            by_type.setdefault(card.target.type, []).append(card)
    for kind, group in by_type.items():
        model = _CARD_TARGETS[kind]
        targets = [card.target.id for card in group if card.target]
        alive = set(session.scalars(select(model.id).where(model.id.in_(targets))))
        for card in group:
            card.target_deleted = card.target is not None and card.target.id not in alive


# --- 보내기 ---


def _count_since(session: Session, user: User, since: datetime) -> int:
    count = session.scalar(
        select(func.count())
        .select_from(Message)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Conversation.user_id == user.id,
            Message.role == "user",
            Message.created_at > since,
        )
    )
    return count or 0


def _check_rate(session: Session, user: User, now: datetime) -> None:
    sent = _count_since(session, user, now - timedelta(minutes=1))
    if sent >= MESSAGES_PER_MINUTE:
        raise ApiError("too_many_requests", headers={"Retry-After": "60"})
    if _count_since(session, user, now - timedelta(days=1)) >= MESSAGES_PER_DAY:
        raise ApiError("too_many_requests", headers={"Retry-After": "3600"})


def send_message(
    session: Session,
    user: User,
    conversation_id: uuid.UUID,
    body: schemas.MessageCreate,
    ai: AiServices,
) -> schemas.ChatReply:
    """run_once 안에서 부른다. 실패하면 메시지와 기록이 모두 저장되지 않는다."""
    conversation = owned_conversation(session, user, conversation_id, lock=True)
    now = datetime.now(UTC)
    _check_rate(session, user, now)

    content = body.content or ""
    if conversation.last_message_at is None:
        conversation.title = " ".join(content.split())[:_TITLE_LENGTH] or "사진 기록"
    user_message = Message(
        conversation_id=conversation.id,
        role="user",
        content=content,
        input_source=body.input_source,
        created_at=now,
    )
    session.add(user_message)
    session.flush()

    pet = session.get_one(Pet, conversation.pet_id)
    batch = (
        uploads.attach_message(session, pet, body.photo_upload_id, user_message)
        if body.photo_upload_id
        else None
    )
    recorded = Recorder(
        session,
        user=user,
        pet=pet,
        conversation=conversation,
        message=user_message,
        now=now,
        batch=batch,
    ).record(ai)
    if kinds := guard.private_kinds(content):
        recorded.cards.append(cards.masked(kinds))

    return _reply(session, conversation, user_message, recorded, now, ai)


def _reply(
    session: Session,
    conversation: Conversation,
    user_message: Message,
    recorded: Recorded,
    now: datetime,
    ai: AiServices,
) -> schemas.ChatReply:
    user_message.intents = recorded.intents
    # 경고와 질문의 답은 정해진 문구만 보여 준다.
    is_guidance = any(card.kind in ("warning", "answer") for card in recorded.cards)
    pet_name = session.get_one(Pet, conversation.pet_id).name
    opening, shown = recorded.opening, recorded.cards
    if opening is None and not is_guidance:
        text = user_message.content
        has_question = any(card.kind in ("question", "follow_up") for card in shown)
        turns = dialogue.recent_turns(session, conversation, user_message)
        pet = session.get_one(Pet, conversation.pet_id)
        # 떠나보낸 아이의 이야기는 AI에게 맡기지 않는다.
        can_talk = not recorded.is_talk or not greeting.has_farewell(session, pet, now)
        line = can_talk and warmth.write(
            ai.reply_writer,
            recorded.saved,
            text,
            turns,
            pet_name,
            is_talk=recorded.is_talk,
            saved=[cards.as_line(card) for card in shown if card.kind == "saved"],
        )
        if line and recorded.is_talk:  # 정해진 안내 대신 이야기를 이어간다.
            opening, shown = line, [card for card in shown if card is not recorded.cards[0]]
        elif line:
            opening = tone.with_suggestion(line, recorded.saved, has_question)
        else:
            opening = tone.opening(recorded.saved, text, pet_name, has_question=has_question)
    assistant_message = add_reply(
        session,
        conversation,
        shown,
        after=now,
        sources=recorded.sources,
        pet_names=recorded.pet_names,
        opening=opening,
    )

    user_out, assistant_out = _to_schemas(session, [user_message, assistant_message])
    return schemas.ChatReply(
        user_message=user_out,
        assistant_message=assistant_out,
        conversation_state=conversation.state,
    )


def press_action(
    session: Session, user: User, conversation_id: uuid.UUID, action_id: str, ai: AiServices
) -> schemas.ChatReply:
    """되묻는 카드의 버튼으로 답한다. 누른 버튼의 이름을 보호자의 말로 남긴다."""
    conversation = owned_conversation(session, user, conversation_id, lock=True)
    now = datetime.now(UTC)
    _check_rate(session, user, now)
    pending = conversation.pending_payload or {}
    label = pending.get("actions", {}).get(action_id)
    if conversation.state != "awaiting_clarification" or label is None:
        raise ApiError("action_expired")
    message = Message(
        conversation_id=conversation.id,
        role="user",
        content=label,
        input_source="text",
        created_at=now,
    )
    session.add(message)
    session.flush()
    recorded = Recorder(
        session,
        user=user,
        pet=session.get_one(Pet, conversation.pet_id),
        conversation=conversation,
        message=message,
        now=now,
    ).answer_with_button(action_id.partition(".")[0], ai)
    return _reply(session, conversation, message, recorded, now, ai)
