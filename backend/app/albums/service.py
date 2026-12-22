"""앨범 요청, 조회, 확정, 내려받기, 취소 (API-088, 096~099).

앨범은 보관하지 않는다. 반려동물마다 하나만 있고, 내려받거나 취소하면 파일과 함께 지운다.
"""

import uuid
from collections.abc import Sequence
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.albums import schemas
from app.albums.models import Album
from app.core.errors import ApiError, ErrorDetail
from app.core.jobs import enqueue, enqueue_file_delete
from app.core.storage import FileStorage
from app.feed.models import FeedPost, Photo
from app.pets.models import Pet

PREPARE, RENDER = "album_prepare", "album_render"
RENDER_FAILED = "render_failed"
# 화면을 닫아 버려 취소하지 못한 앨범을 치우는 기한
KEEP_FOR = timedelta(hours=24)


def file_key(album: Album) -> str:
    """앨범마다 경로가 하나라서, 다시 만들어도 이전 파일이 남지 않는다."""
    return f"albums/{album.user_id}/{album.id}.pdf"


def view(album: Album) -> schemas.Album:
    return schemas.Album(
        id=album.id,
        status=album.status,
        title=album.title,
        topic=album.topic,
        period_start=album.period_start,
        period_end=album.period_end,
        pages=[schemas.AlbumPage.model_validate(page) for page in album.pages],
        error_code=album.error_code,
    )


def _delete(session: Session, album: Album) -> None:
    enqueue_file_delete(session, [file_key(album)], album.user_id)
    session.delete(album)


def _owned(session: Session, pet: Pet, album_id: uuid.UUID, *, lock: bool = False) -> Album:
    query = select(Album).where(Album.id == album_id, Album.pet_id == pet.id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    album = session.scalar(query)
    if album is None:
        raise ApiError("not_found")
    return album


# --- 만들기 ---


def _photos_in(
    session: Session, pet: Pet, date_from: date, date_to: date
) -> Sequence[tuple[uuid.UUID, uuid.UUID]]:
    """기간 안의 (사진, 게시물). 활동일순, 게시물 안의 사진 순서대로."""
    return session.execute(
        select(Photo.id, FeedPost.id)
        .join(FeedPost, FeedPost.id == Photo.post_id)
        .where(FeedPost.pet_id == pet.id, FeedPost.activity_date.between(date_from, date_to))
        .order_by(FeedPost.activity_date, FeedPost.id, Photo.position)
    ).all()


def _choose(rows: Sequence[tuple[uuid.UUID, uuid.UUID]]) -> list[uuid.UUID]:
    """사진이 너무 많으면 게시물마다 한 장씩 돌아가며 고른다. 한 날에 몰리지 않게 한다."""
    by_post: dict[uuid.UUID, list[uuid.UUID]] = {}
    for photo_id, post_id in rows:
        by_post.setdefault(post_id, []).append(photo_id)
    chosen: set[uuid.UUID] = set()
    posts = list(by_post.values())
    if len(posts) > schemas.MAX_PHOTOS:  # 게시물이 더 많으면 기간 전체에서 고르게 고른다.
        step = len(posts) / schemas.MAX_PHOTOS
        posts = [posts[int(index * step)] for index in range(schemas.MAX_PHOTOS)]
    turn = 0
    while len(chosen) < schemas.MAX_PHOTOS and any(len(photos) > turn for photos in posts):
        for photos in posts:
            if len(photos) > turn and len(chosen) < schemas.MAX_PHOTOS:
                chosen.add(photos[turn])
        turn += 1
    return [photo_id for photo_id, _ in rows if photo_id in chosen]


def create(session: Session, pet: Pet, body: schemas.AlbumCreate) -> schemas.Album:
    """run_once 안에서 부른다. 고른 사진은 쪽을 나누기 전까지 한 쪽에 한 장씩 적어 둔다."""
    session.execute(select(Pet.id).where(Pet.id == pet.id).with_for_update())
    rows = _photos_in(session, pet, body.date_from, body.date_to)
    if body.photo_ids is not None:
        wanted = set(body.photo_ids)
        rows = [row for row in rows if row[0] in wanted]
        if len(rows) != len(wanted):
            detail = ErrorDetail(field="photo_ids", reason="고른 기간의 사진만 넣을 수 있어요.")
            raise ApiError("validation_error", details=[detail])
    if not rows:
        raise ApiError("no_photos")
    for album in session.scalars(select(Album).where(Album.pet_id == pet.id).with_for_update()):
        if album.status in ("preparing", "rendering"):
            raise ApiError("album_in_progress")
        _delete(session, album)

    period = f"{body.date_from:%Y.%m.%d} ~ {body.date_to:%Y.%m.%d}"
    album = Album(
        user_id=pet.user_id,
        pet_id=pet.id,
        status="preparing",
        title=body.title or body.topic or f"{pet.name}, {period}",
        topic=body.topic,
        period_start=body.date_from,
        period_end=body.date_to,
        pages=[],
    )
    session.add(album)
    session.flush()
    photo_ids = [str(photo_id) for photo_id in _choose(rows)]
    enqueue(session, PREPARE, {"album_id": str(album.id), "photo_ids": photo_ids}, album.user_id)
    return view(album)


# --- 조회와 확정 ---


def read(session: Session, pet: Pet, album_id: uuid.UUID) -> schemas.Album:
    return view(_owned(session, pet, album_id))


def approve(
    session: Session, pet: Pet, album_id: uuid.UUID, body: schemas.AlbumApproval
) -> schemas.Album:
    """run_once 안에서 부른다. PDF에 실패했을 때는 같은 앨범으로 다시 만든다."""
    album = _owned(session, pet, album_id, lock=True)
    can_retry = album.status == "failed" and album.error_code == RENDER_FAILED
    if album.status != "review" and not can_retry:
        raise ApiError("invalid_status")
    photo_ids = {photo_id for page in body.pages for photo_id in page.photo_ids}
    mine = set(
        session.scalars(
            select(Photo.id).where(
                Photo.id.in_(photo_ids), Photo.pet_id == pet.id, Photo.post_id.is_not(None)
            )
        )
    )
    if mine != photo_ids:
        raise ApiError("not_found")
    album.title = body.title
    album.pages = [page.model_dump(mode="json") for page in body.pages]
    album.status, album.error_code = "rendering", None
    enqueue(session, RENDER, {"album_id": str(album.id)}, album.user_id)
    session.flush()
    return view(album)


# --- 내려받기와 취소 ---


def read_file(
    session: Session, pet: Pet, album_id: uuid.UUID, storage: FileStorage
) -> tuple[str, bytes]:
    album = _owned(session, pet, album_id)
    if album.status != "completed" or album.storage_key is None:
        raise ApiError("invalid_status")
    try:
        return album.title, storage.read(album.storage_key)
    except FileNotFoundError:
        raise ApiError("not_found") from None


def forget(session: Session, pet: Pet, album_id: uuid.UUID) -> None:
    """내려받기가 끝난 뒤 부른다. 그사이 지워졌으면 그냥 넘어간다."""
    album = session.scalar(select(Album).where(Album.id == album_id, Album.pet_id == pet.id))
    if album:
        _delete(session, album)
        session.commit()


def cancel(session: Session, pet: Pet, album_id: uuid.UUID) -> None:
    """만드는 중이어도 지운다. 작업자는 앨범이 없으면 만든 파일을 버린다."""
    _delete(session, _owned(session, pet, album_id, lock=True))
    session.commit()


def delete_abandoned(session: Session, now: datetime) -> None:
    """화면을 닫아 남은 앨범과 파일을 지운다. commit하지 않는다."""
    for album in session.scalars(
        select(Album).where(Album.updated_at < now - KEEP_FOR).with_for_update(skip_locked=True)
    ):
        _delete(session, album)
