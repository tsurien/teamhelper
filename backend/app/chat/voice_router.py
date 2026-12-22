"""음성 인식 키 발급 API (API-027)."""

from fastapi import APIRouter, Response

from app.chat import voice
from app.chat.schemas import VoiceSession
from app.core.errors import error_responses
from app.core.security import OwnedPet

router = APIRouter(prefix="/api/v1/pets/{pet_id}/voice-sessions", tags=["chat"])


@router.post(
    "",
    status_code=201,
    response_model=VoiceSession,
    summary="음성 인식 키 발급 (API-027)",
    responses=error_responses(
        "too_many_requests", "ai_unavailable", "ai_timeout", access="OWNER", writes=True
    ),
)
def create_voice_session(pet: OwnedPet, response: Response) -> VoiceSession:
    response.headers["Cache-Control"] = "no-store"
    return voice.create_session(pet.user_id)
