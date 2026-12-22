"""홈 요약 API (API-019). 여러 도메인의 최근 기록을 모아 준다."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.activities import records
from app.activities.schemas import Activity
from app.core.db import SessionDep
from app.core.errors import error_responses
from app.core.schemas import CursorQuery, DateRangeQuery
from app.core.security import OwnedPet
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
