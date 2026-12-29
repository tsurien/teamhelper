"""앨범 요청·응답 모델 (API 설계서 6.30, 6.31)."""

import uuid
from datetime import date
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.core.errors import field_error
from app.core.schemas import PastDate

MAX_PHOTOS = 30
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Status = Literal["preparing", "review", "rendering", "completed", "failed"]
Layout = Literal["single", "two", "grid"]


class AlbumPage(BaseModel):
    """앨범 쪽 (6.30)"""

    photo_ids: list[uuid.UUID] = Field(min_length=1, max_length=4)
    text: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    layout: Layout


class Album(BaseModel):
    """앨범 (6.31)"""

    id: uuid.UUID
    status: Status
    title: str
    topic: str | None
    period_start: date
    period_end: date
    pages: list[AlbumPage]
    error_code: str | None


class AlbumCreate(BaseModel):
    """앨범 만들기 요청 (API-088)"""

    title: Title | None = None
    topic: Title | None = None
    date_from: date
    date_to: PastDate
    photo_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=MAX_PHOTOS)

    @model_validator(mode="after")
    def _period(self) -> Self:
        if self.date_to < self.date_from:
            raise field_error("date_to", "시작일과 같거나 이후여야 해요.")
        return self


class AlbumApproval(BaseModel):
    """앨범 확정 요청 (API-097)"""

    title: Title
    pages: list[AlbumPage] = Field(min_length=1, max_length=30)

    @model_validator(mode="after")
    def _photos(self) -> Self:
        photo_ids = [photo_id for page in self.pages for photo_id in page.photo_ids]
        if len(photo_ids) != len(set(photo_ids)):
            raise field_error("pages", "사진 1장은 한 쪽에만 넣을 수 있어요.")
        if len(photo_ids) > MAX_PHOTOS:
            raise field_error("pages", f"사진은 {MAX_PHOTOS}장까지 넣을 수 있어요.")
        return self
