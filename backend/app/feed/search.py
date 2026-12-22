"""피드 검색 (FR-027, FR-041). 저장된 날짜, 글, 사진 설명, 태그, 활동으로만 찾는다."""

import uuid
from collections.abc import Sequence
from datetime import date

from sqlalchemy import exists, or_, select, tuple_
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.core.pagination import decode_cursor, split_page
from app.core.schemas import CursorQuery, SearchConditions
from app.feed.models import FeedPost, FeedPostTag, Photo


def _has_keyword(word: str):
    """글, 태그, 사진 설명, 활동의 제목·내용 가운데 하나에 낱말이 있는지."""
    return or_(
        FeedPost.content.icontains(word, autoescape=True),
        exists().where(
            FeedPostTag.post_id == FeedPost.id, FeedPostTag.tag.icontains(word, autoescape=True)
        ),
        exists().where(
            Photo.post_id == FeedPost.id, Photo.comment.icontains(word, autoescape=True)
        ),
        exists().where(
            Activity.id == FeedPost.activity_id,
            or_(
                Activity.title.icontains(word, autoescape=True),
                Activity.description.icontains(word, autoescape=True),
            ),
        ),
    )


def search_posts(
    session: Session, pet_id: uuid.UUID, conditions: SearchConditions, page: CursorQuery
) -> tuple[Sequence[FeedPost], str | None]:
    """조건을 모두 만족하는 게시물을 활동일 최신순으로 준다. 활동 유형은 하나만 맞아도 된다."""
    query = select(FeedPost).where(FeedPost.pet_id == pet_id)
    if conditions.date_from:
        query = query.where(FeedPost.activity_date >= conditions.date_from)
    if conditions.date_to:
        query = query.where(FeedPost.activity_date <= conditions.date_to)
    if conditions.activity_types:
        query = query.where(
            exists().where(
                Activity.id == FeedPost.activity_id,
                Activity.activity_type.in_(conditions.activity_types),
            )
        )
    for tag in conditions.tags:
        query = query.where(
            exists().where(FeedPostTag.post_id == FeedPost.id, FeedPostTag.tag == tag)
        )
    for word in conditions.keywords:
        query = query.where(_has_keyword(word))
    if page.cursor:
        position = decode_cursor(page.cursor, date.fromisoformat)
        query = query.where(tuple_(FeedPost.activity_date, FeedPost.id) < position)
    rows = session.scalars(
        query.order_by(FeedPost.activity_date.desc(), FeedPost.id.desc()).limit(page.limit + 1)
    ).all()
    return split_page(rows, page.limit, lambda post: (post.activity_date.isoformat(), post.id))
