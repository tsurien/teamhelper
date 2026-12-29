"""홈 요약 API (API-019)와 먼저 묻기(API-100), 인사(API-101). 여러 도메인의 최근 기록을 모아 준다."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.activities import records
from app.activities.schemas import Activity
from app.chat import check_in, greeting
from app.chat.schemas import CheckInResult, Greeting
from app.core.db import SessionDep
from app.core.errors import error_responses
from app.core.schemas import CursorQuery, DateRangeQuery
from app.core.security import CurrentUser, OwnedPet
from app.feed import posts
from app.feed.schemas import FeedPost
from app.health import service as health
from app.health import visits
from app.health.schemas import HealthNote, MedicalVisit
from app.schedules import service as schedules
from app.schedules.schemas import Occurrence

router = APIRouter(prefix="/api/v1/pets/{pet_id}", tags=["home"])


class Home(BaseModel):
    """홈 요약 (6.40)"""

    recent_posts: list[FeedPost]
    recent_activities: list[Activity]
    recent_health_notes: list[HealthNote]
    recent_medical_visits: list[MedicalVisit]
    upcoming_occurrences: list[Occurrence]


def _first(limit: int) -> CursorQuery:
    return CursorQuery(limit=limit, cursor=None)


@router.get(
    "/home",
    response_model=Home,
    summary="홈 요약 조회 (API-019)",
    responses=error_responses(access="OWNER"),
)
def read_home(pet: OwnedPet, session: SessionDep) -> Home:
    any_day = DateRangeQuery(date_from=None, date_to=None)
    return Home(
        recent_posts=posts.list_feed(session, pet, any_day, _first(4)).items,
        recent_activities=records.list_activities(session, pet, any_day, _first(4)).items,
        recent_health_notes=health.list_notes(session, pet, _first(3)).items,
        recent_medical_visits=visits.list_visits(session, pet, _first(2)).items,
        upcoming_occurrences=schedules.upcoming(session, pet, 3),
    )


@router.post(
    "/check-in",
    response_model=CheckInResult,
    summary="접속했을 때 먼저 묻기 (API-100)",
    responses=error_responses(access="OWNER", writes=True),
)
def check_in_now(user: CurrentUser, pet: OwnedPet, session: SessionDep) -> CheckInResult:
    """끝난 일정이 있으면 챗봇에 질문을 남기고, 남은 일정이 있으면 알려 준다."""
    return CheckInResult(check_in=check_in.find(session, user, pet, datetime.now(UTC)))


@router.get(
    "/greeting",
    response_model=Greeting,
    summary="새 대화의 첫인사 (API-101)",
    responses=error_responses(access="OWNER"),
)
def get_greeting(
    pet: OwnedPet,
    session: SessionDep,
    seen: Annotated[list[str] | None, Query(max_length=30)] = None,
) -> Greeting:
    """지난 기록에서 하나만 골라 인사한다. seen에 있는 인사는 다시 하지 않는다."""
    return greeting.find(session, pet, datetime.now(UTC), seen or [])
