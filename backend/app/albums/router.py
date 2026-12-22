"""앨범 API (API-088, 096~099, P1)."""

import uuid
from collections.abc import Iterator
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from app.albums import service
from app.albums.schemas import Album, AlbumApproval, AlbumCreate
from app.core.db import SessionDep
from app.core.errors import error_responses
from app.core.idempotency import IdempotencyKeyHeader, hash_request, run_once
from app.core.security import OwnedPet
from app.core.storage import StorageDep

router = APIRouter(prefix="/api/v1/pets/{pet_id}/albums", tags=["albums"])
_CHUNK = 64 * 1024


@router.post(
    "",
    status_code=202,
    response_model=Album,
    summary="앨범 만들기 (API-088)",
    responses=error_responses(
        "no_photos", "album_in_progress", access="OWNER", writes=True, idempotent=True
    ),
)
def create_album(
    pet: OwnedPet,
    body: AlbumCreate,
    idempotency_key: IdempotencyKeyHeader,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    request_hash = hash_request("POST", request.url.path, body.model_dump_json().encode())
    return run_once(
        session,
        pet.user_id,
        idempotency_key,
        request_hash,
        lambda tx: (202, service.create(tx, pet, body)),
    ).to_response()


@router.get(
    "/{album_id}",
    response_model=Album,
    summary="앨범 조회 (API-096)",
    responses=error_responses(access="OWNER"),
)
def read_album(pet: OwnedPet, album_id: uuid.UUID, session: SessionDep) -> Album:
    return service.read(session, pet, album_id)


@router.post(
    "/{album_id}/approval",
    status_code=202,
    response_model=Album,
    summary="앨범 확정 (API-097)",
    responses=error_responses("invalid_status", access="OWNER", writes=True, idempotent=True),
)
def approve_album(
    pet: OwnedPet,
    album_id: uuid.UUID,
    body: AlbumApproval,
    idempotency_key: IdempotencyKeyHeader,
    request: Request,
    session: SessionDep,
) -> JSONResponse:
    request_hash = hash_request("POST", request.url.path, body.model_dump_json().encode())
    return run_once(
        session,
        pet.user_id,
        idempotency_key,
        request_hash,
        lambda tx: (202, service.approve(tx, pet, album_id, body)),
    ).to_response()


@router.get(
    "/{album_id}/file",
    response_class=StreamingResponse,
    summary="앨범 내려받기 (API-098)",
    responses={
        200: {"content": {"application/pdf": {}}, "description": "앨범 PDF"},
        **error_responses("invalid_status", access="OWNER"),
    },
)
def download_album(
    pet: OwnedPet, album_id: uuid.UUID, session: SessionDep, storage: StorageDep
) -> StreamingResponse:
    """끝까지 보낸 뒤에만 앨범을 지운다. 중간에 끊기면 다시 받을 수 있다."""
    title, data = service.read_file(session, pet, album_id, storage)

    def chunks() -> Iterator[bytes]:
        for start in range(0, len(data), _CHUNK):
            yield data[start : start + _CHUNK]

    return StreamingResponse(
        chunks(),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(title + '.pdf')}",
            "Content-Length": str(len(data)),
            "Cache-Control": "no-store",
        },
        background=BackgroundTask(service.forget, session, pet, album_id),
    )


@router.delete(
    "/{album_id}",
    status_code=204,
    summary="앨범 취소 (API-099)",
    responses=error_responses(access="OWNER", writes=True),
)
def cancel_album(pet: OwnedPet, album_id: uuid.UUID, session: SessionDep) -> None:
    service.cancel(session, pet, album_id)
