"""챗봇 API (API-020~026)."""

import uuid

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.ai.provider import AiDep
from app.chat import conversations, service
from app.chat.examples import CHAT_REPLY, CONVERSATION, MESSAGES
from app.chat.schemas import (
    ActionPress,
    ChatReply,
    Conversation,
    ConversationDetail,
    Message,
    MessageCreate,
)
from app.core.db import SessionDep
from app.core.errors import error_responses
from app.core.idempotency import IdempotencyKeyHeader, hash_request, run_once
from app.core.schemas import CursorDep, Page
from app.core.security import CurrentUser
from app.core.stub import example

router = APIRouter(prefix="/api/v1/conversations", tags=["chat"])


@router.post(
    "",
    status_code=201,
    response_model=Conversation,
    summary="대화 시작 (API-020)",
    responses={
        201: example(CONVERSATION),
        **error_responses("pet_required", access="USER", writes=True),
    },
)
def create_conversation(user: CurrentUser, session: SessionDep) -> Conversation:
    return service.create_conversation(session, user)


@router.get(
    "",
    response_model=Page[Conversation],
    summary="대화 목록 조회 (API-021)",
    responses=error_responses("validation_error", access="USER"),
)
def list_conversations(
    page: CursorDep, user: CurrentUser, session: SessionDep
) -> Page[Conversation]:
    return conversations.list_conversations(session, user, page)


@router.get(
    "/{conversation_id}",
    response_model=ConversationDetail,
    summary="대화 상세 조회 (API-022)",
    responses=error_responses(access="OWNER"),
)
def read_conversation(
    conversation_id: uuid.UUID, user: CurrentUser, session: SessionDep
) -> ConversationDetail:
    return conversations.read_conversation(session, user, conversation_id)


@router.delete(
    "/{conversation_id}",
    status_code=204,
    summary="대화 삭제 (API-023)",
    responses=error_responses(access="OWNER", writes=True),
)
def delete_conversation(conversation_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> None:
    conversations.delete_conversation(session, user, conversation_id)


@router.get(
    "/{conversation_id}/messages",
    response_model=Page[Message],
    summary="메시지 조회 (API-024)",
    responses={200: example(MESSAGES), **error_responses(access="OWNER")},
)
def list_messages(
    conversation_id: uuid.UUID, page: CursorDep, user: CurrentUser, session: SessionDep
) -> Page[Message]:
    return service.list_messages(session, user, conversation_id, page)


@router.post(
    "/{conversation_id}/messages",
    response_model=ChatReply,
    summary="메시지 보내기 (API-025)",
    responses={
        200: example(CHAT_REPLY),
        **error_responses(
            "invalid_status",
            "too_many_requests",
            "ai_unavailable",
            "ai_timeout",
            access="OWNER",
            writes=True,
            idempotent=True,
        ),
    },
)
def send_message(
    conversation_id: uuid.UUID,
    body: MessageCreate,
    idempotency_key: IdempotencyKeyHeader,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    ai: AiDep,
) -> JSONResponse:
    request_hash = hash_request("POST", request.url.path, body.model_dump_json().encode())
    return run_once(
        session,
        user.id,
        idempotency_key,
        request_hash,
        lambda tx: (200, service.send_message(tx, user, conversation_id, body, ai)),
    ).to_response()


@router.post(
    "/{conversation_id}/actions",
    response_model=ChatReply,
    summary="카드 버튼 응답 (API-026)",
    responses={
        200: example(CHAT_REPLY),
        **error_responses(
            "action_expired",
            "too_many_requests",
            "ai_unavailable",
            "ai_timeout",
            access="OWNER",
            writes=True,
            idempotent=True,
        ),
    },
)
def press_action(
    conversation_id: uuid.UUID,
    body: ActionPress,
    idempotency_key: IdempotencyKeyHeader,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    ai: AiDep,
) -> JSONResponse:
    request_hash = hash_request("POST", request.url.path, body.model_dump_json().encode())
    return run_once(
        session,
        user.id,
        idempotency_key,
        request_hash,
        lambda tx: (200, service.press_action(tx, user, conversation_id, body.action_id, ai)),
    ).to_response()
