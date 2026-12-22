"""앨범 쪽 구성과 PDF 만들기 작업 (FR-058~063)."""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.errors import AiError
from app.ai.schemas import AlbumPageFacts
from app.albums import pdf
from app.albums.models import Album
from app.albums.schemas import AlbumPage, Layout
from app.albums.service import PREPARE, RENDER, RENDER_FAILED, file_key
from app.core.jobs import JobContext, JobHandler
from app.feed.models import FeedPost, Photo
from app.pets.models import Pet

logger = logging.getLogger("crumbie.jobs")

_PER_PAGE = 4
_TEXT_LENGTH = 500
_LAYOUTS: dict[int, Layout] = {1: "single", 2: "two", 3: "grid", 4: "grid"}


def _album(
    session: Session, payload: dict[str, Any], status: str, *, lock: bool = False
) -> Album | None:
    """취소했거나 이미 끝난 앨범이면 None."""
    query = select(Album).where(Album.id == uuid.UUID(payload["album_id"]))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    album = session.scalar(query)
    return album if album and album.status == status else None


# --- 쪽 구성 ---


def _prepare(session: Session, payload: dict[str, Any], context: JobContext) -> None:
    """같은 게시물의 사진을 한 쪽에 4장까지 모은다. 여러 상황을 한 쪽에 섞지 않는다."""
    album = _album(session, payload, "preparing")
    if album is None:
        return
    photo_ids = [uuid.UUID(value) for value in payload["photo_ids"]]
    by_post: dict[uuid.UUID, list[Photo]] = {}
    posts: dict[uuid.UUID, tuple[FeedPost, Activity | None]] = {}
    for photo, post, activity in session.execute(
        select(Photo, FeedPost, Activity)
        .join(FeedPost, FeedPost.id == Photo.post_id)
        .outerjoin(Activity, Activity.id == FeedPost.activity_id)
        .where(Photo.id.in_(photo_ids), Photo.pet_id == album.pet_id)
        .order_by(FeedPost.activity_date, FeedPost.id, Photo.position)
    ):
        by_post.setdefault(post.id, []).append(photo)
        posts[post.id] = (post, activity)

    pages: list[AlbumPage] = []
    facts: list[AlbumPageFacts] = []
    for post_id, photos in by_post.items():
        post, activity = posts[post_id]
        for start in range(0, len(photos), _PER_PAGE):
            part = photos[start : start + _PER_PAGE]
            is_first = start == 0  # 같은 글을 쪽마다 되풀이하지 않는다.
            pages.append(
                AlbumPage(photo_ids=[photo.id for photo in part], layout=_LAYOUTS[len(part)])
            )
            described = [activity.title, activity.description] if activity and is_first else []
            facts.append(
                AlbumPageFacts(
                    day=post.activity_date,
                    record=post.content if is_first else None,
                    activity=" / ".join(text for text in described if text) or None,
                    comments=[photo.comment for photo in part if photo.comment],
                )
            )
    pet_name = session.scalar(select(Pet.name).where(Pet.id == album.pet_id)) or ""
    for page, text in zip(pages, _texts(context, facts, pet_name, album.topic), strict=True):
        page.text = text

    album = _album(session, payload, "preparing", lock=True)
    if album is None:
        return
    album.pages = [page.model_dump(mode="json") for page in pages]
    album.status = "review" if pages else "failed"
    album.error_code = None if pages else "no_photos"
    session.flush()


def _texts(
    context: JobContext, facts: list[AlbumPageFacts], pet_name: str, topic: str | None
) -> list[str | None]:
    """기록이 없는 쪽에는 문구를 넣지 않는다. AI를 쓸 수 없으면 기록을 그대로 넣는다."""
    records = [page.record or (page.comments[0] if page.comments else None) for page in facts]
    try:
        written = context.ai.album_writer.write(facts, pet_name, topic)
        if len(written) != len(facts):
            raise AiError("page count does not match")
    except AiError as error:
        logger.warning("album text falls back to records: %s", type(error).__name__)
        written = records
    return [
        (text or "").strip()[:_TEXT_LENGTH] or None
        if fact.record or fact.activity or fact.comments
        else None
        for fact, text in zip(facts, written, strict=True)
    ]


def _give_up_prepare(session: Session, payload: dict[str, Any]) -> None:
    if album := _album(session, payload, "preparing", lock=True):
        album.status, album.error_code = "failed", "prepare_failed"


# --- PDF ---


def _render(session: Session, payload: dict[str, Any], context: JobContext) -> None:
    album = _album(session, payload, "rendering")
    if album is None:
        return
    key = file_key(album)
    pages = [AlbumPage.model_validate(page) for page in album.pages]
    photo_ids = [photo_id for page in pages for photo_id in page.photo_ids]
    keys = {
        photo_id: storage_key
        for photo_id, storage_key in session.execute(
            select(Photo.id, Photo.storage_key).where(Photo.id.in_(photo_ids))
        )
    }
    data = pdf.build(
        title=album.title,
        period=(album.period_start, album.period_end),
        pages=pages,
        read_photo=lambda photo_id: context.storage.read(keys[photo_id]),
    )
    context.storage.save(key, data)
    album = _album(session, payload, "rendering", lock=True)
    if album is None:  # 만드는 동안 취소했다.
        context.storage.delete(key)
        return
    album.status = "completed"
    album.storage_key = key
    album.completed_at = datetime.now(UTC)
    session.flush()


def _give_up_render(session: Session, payload: dict[str, Any]) -> None:
    """쪽 구성은 남겨 다시 확정할 수 있게 한다. 파일은 다음에 같은 경로로 덮어쓴다."""
    if album := _album(session, payload, "rendering", lock=True):
        album.status, album.error_code = "failed", RENDER_FAILED


ALBUM_PREPARE = JobHandler(run=_prepare, give_up=_give_up_prepare)
ALBUM_RENDER = JobHandler(run=_render, give_up=_give_up_render)
__all__ = ["ALBUM_PREPARE", "ALBUM_RENDER", "PREPARE", "RENDER"]
