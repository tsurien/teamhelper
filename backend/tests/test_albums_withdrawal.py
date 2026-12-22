"""앨범(P1)과 회원 탈퇴(P1) 테스트."""

import io
import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import Engine, select, text, update
from sqlalchemy.orm import Session

from app.ai.errors import AiTimeoutError
from app.ai.fakes import fake_ai_services
from app.ai.interfaces import AiServices
from app.albums import jobs as album_jobs
from app.albums.models import Album
from app.auth.models import User
from app.auth.withdrawal import resume_failed
from app.core import jobs
from app.core.cleanup import delete_old_rows
from app.core.clock import today_kst
from app.core.jobs import JobContext
from app.core.models import Job
from app.core.storage import LocalStorage
from app.worker import run_pending
from tests.conftest import Member


@pytest.fixture(autouse=True)
def no_leftover_jobs(db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    db.execute(update(Job).where(Job.status.in_(["queued", "running"])).values(status="failed"))
    db.commit()
    monkeypatch.setattr(jobs, "RETRY_AFTER", timedelta(0))


@pytest.fixture
def work(engine: Engine, storage: LocalStorage) -> Callable[..., int]:
    def run(ai: AiServices | None = None) -> int:
        return run_pending(engine, JobContext(ai=ai or fake_ai_services(), storage=storage))

    return run


def _photo(width: int = 90, height: int = 60) -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (width, height), (200, 120, 40)).save(output, "JPEG")
    return output.getvalue()


def _post(member: Member, work: Callable[..., int], count: int, content: str) -> None:
    files = [("files", (f"{index}.jpg", _photo())) for index in range(count)]
    upload = member.send("POST", f"/pets/{member.pet_id}/photo-uploads", files=files).json()
    body = {"content": content, "input_source": "text", "photo_upload_id": upload["id"]}
    assert member.post(f"/conversations/{member.talk()}/messages", body).status_code == 200
    work()


def _request(member: Member, **body: Any):
    today = today_kst().isoformat()
    path = f"/pets/{member.pet_id}/albums"
    return member.post(path, {"date_from": today, "date_to": today} | body)


def _path(member: Member, album: dict[str, Any]) -> str:
    return f"/pets/{member.pet_id}/albums/{album['id']}"


def _approve(member: Member, album: dict[str, Any], **changes: Any):
    body = {"title": album["title"], "pages": album["pages"]} | changes
    return member.post(f"{_path(member, album)}/approval", body)


def _files(storage: LocalStorage, folder: str) -> list[Path]:
    root = storage._root / folder
    return [path for path in root.rglob("*") if path.is_file()] if root.exists() else []


def test_album_is_made_downloaded_and_forgotten(
    member: Member,
    new_member: Callable[..., Member],
    work: Callable[..., int],
    storage: LocalStorage,
):
    _post(member, work, 6, "공원에서 첫눈을 봤어. 신나게 산책했어")
    asked = _request(member, topic="눈 오는 날")
    assert asked.status_code == 202, asked.text
    assert (asked.json()["status"], asked.json()["title"]) == ("preparing", "눈 오는 날")
    assert _request(member).json()["error"]["code"] == "album_in_progress"
    work()
    album = member.get(_path(member, asked.json())).json()
    assert album["status"] == "review"
    assert [(len(page["photo_ids"]), page["layout"]) for page in album["pages"]] == [
        (4, "grid"),
        (2, "two"),
    ]
    assert [page["text"] for page in album["pages"]] == ["공원에서 첫눈을 봤어.", None]
    file_path = f"{_path(member, album)}/file"
    assert member.get(file_path).json()["error"]["code"] == "invalid_status"

    album["pages"][1]["text"] = "이제는 초코가 먼저 현관에 앉는다 🐶 <b>"
    approved = _approve(member, album, title="초코의 첫 겨울")
    assert approved.status_code == 202 and approved.json()["status"] == "rendering"
    assert _approve(member, album).json()["error"]["code"] == "invalid_status"
    work()
    assert member.get(_path(member, album)).json()["status"] == "completed"
    assert new_member().get(file_path).status_code == 404

    file = member.get(file_path)
    assert file.headers["Content-Type"] == "application/pdf"
    reader = PdfReader(io.BytesIO(file.content))
    assert len(reader.pages) == 3
    assert "초코의 첫 겨울" in reader.pages[0].extract_text()
    assert "먼저 현관에 앉는다" in reader.pages[2].extract_text()
    assert member.get(file_path).status_code == 404  # 내려받은 앨범은 남기지 않는다.
    work()
    assert _files(storage, "albums") == []


def test_album_conditions(
    member: Member, new_member: Callable[..., Member], work: Callable[..., int]
):
    assert _request(member).json()["error"]["code"] == "no_photos"
    tomorrow = (today_kst() + timedelta(days=1)).isoformat()
    assert _request(member, date_to=tomorrow).status_code == 400
    assert _request(member, photo_ids=[str(uuid.uuid4())]).status_code == 400
    _post(member, work, 2, "산책했어")
    photos = member.get(f"/pets/{member.pet_id}/photos").json()["items"]
    chosen = _request(member, photo_ids=[photos[0]["id"]]).json()
    work()
    album = member.get(_path(member, chosen)).json()
    assert album["pages"][0]["photo_ids"] == [photos[0]["id"]]

    page = album["pages"][0]
    assert _approve(member, album, pages=[page, page]).status_code == 400
    assert _approve(member, album, pages=[]).status_code == 400
    other = new_member()
    _post(other, work, 1, "산책했어")
    theirs = other.get(f"/pets/{other.pet_id}/photos").json()["items"][0]["id"]
    assert _approve(member, album, pages=[page | {"photo_ids": [theirs]}]).status_code == 404
    assert other.get(_path(member, album)).status_code == 404
    assert other.send("DELETE", _path(member, album)).status_code == 404

    again = _request(member).json()  # 끝내지 않은 앨범은 새 요청이 대신한다.
    assert member.get(_path(member, album)).status_code == 404
    assert member.send("DELETE", _path(member, again)).status_code == 204
    work()
    assert member.get(_path(member, again)).status_code == 404


def test_album_uses_records_when_ai_fails(member: Member, work: Callable[..., int]):
    _post(member, work, 1, "첫 산책했어. 현관에서 10분이나 달랬어")
    album = _request(member).json()
    services = fake_ai_services()

    class Down:
        def write(self, *_: Any) -> list[str | None]:
            raise AiTimeoutError

    work(replace(services, album_writer=Down()))
    [page] = member.get(_path(member, album)).json()["pages"]
    assert page["text"] == "첫 산책했어. 현관에서 10분이나 달랬어"


def test_failed_pdf_can_be_made_again(
    member: Member, work: Callable[..., int], monkeypatch: pytest.MonkeyPatch, db: Session
):
    _post(member, work, 1, "산책했어")
    asked = _request(member).json()
    work()
    album = member.get(_path(member, asked)).json()
    with monkeypatch.context() as patch:
        patch.setattr(album_jobs.pdf, "build", lambda **_: 1 / 0)
        _approve(member, album)
        work()
    failed = member.get(_path(member, album)).json()
    assert (failed["status"], failed["error_code"]) == ("failed", "render_failed")
    assert failed["pages"] == album["pages"]
    assert _approve(member, failed).status_code == 202
    work()
    assert member.get(_path(member, album)).json()["status"] == "completed"
    assert len(db.scalars(select(Album.id).where(Album.pet_id == member.pet_id)).all()) == 1


def test_cancel_while_rendering_leaves_no_file(
    member: Member,
    work: Callable[..., int],
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
):
    _post(member, work, 1, "산책했어")
    asked = _request(member).json()
    work()
    album = member.get(_path(member, asked)).json()
    build = album_jobs.pdf.build

    def build_and_cancel(**values: Any) -> bytes:
        assert member.send("DELETE", _path(member, album)).status_code == 204
        return build(**values)

    monkeypatch.setattr(album_jobs.pdf, "build", build_and_cancel)
    _approve(member, album)
    work()
    assert _files(storage, "albums") == []


def test_forgotten_album_is_cleaned(
    member: Member, work: Callable[..., int], db: Session, engine: Engine, storage: LocalStorage
):
    _post(member, work, 1, "산책했어")
    asked = _request(member).json()
    work()
    _approve(member, member.get(_path(member, asked)).json())
    work()
    assert len(_files(storage, "albums")) == 1
    delete_old_rows(engine, datetime.now(UTC) + timedelta(hours=25))
    work()
    assert member.get(_path(member, asked)).status_code == 404 and not _files(storage, "albums")


# --- 회원 탈퇴 ---


def _reauth(member: Member) -> None:
    response = member.client.get("/api/v1/auth/oauth/kakao/start", params={"mode": "reauth"})
    assert response.headers["location"] == "/account?result=reauthenticated"


def test_withdrawal_deletes_everything(
    member: Member,
    new_member: Callable[..., Member],
    work: Callable[..., int],
    db: Session,
    storage: LocalStorage,
):
    _post(member, work, 2, "산책하고 기침했어. 5.2kg이야. 내일 병원 가야 해.")
    neighbor = new_member()
    _post(neighbor, work, 1, "산책했어")
    user_id = member.get("/me").json()["id"]
    refused = member.post("/me/withdrawal", {"confirm": True})
    assert refused.json()["error"]["code"] == "reauthentication_required"
    _reauth(member)
    assert member.post("/me/withdrawal", {"confirm": False}).status_code == 400
    access = member.client.cookies["access_token"]
    assert member.post("/me/withdrawal", {"confirm": True}).status_code == 202

    member.client.cookies.set("access_token", access)
    assert member.get("/me").status_code == 401  # 가지고 있던 토큰도 바로 막힌다.
    work()
    assert db.get(User, uuid.UUID(user_id)) is None
    assert not _files(storage, f"photos/{user_id}")
    record = json.loads(storage.read(f"withdrawals/{user_id}.json"))
    assert set(record) == {"user_id", "withdrawn_at"}
    tables = db.execute(
        text(
            "SELECT table_name FROM information_schema.columns "
            "WHERE column_name = 'user_id' AND table_schema = 'public'"
        )
    ).scalars()
    for table in tables:
        count = db.scalar(
            text(f"SELECT count(*) FROM {table} WHERE user_id = :id"), {"id": user_id}
        )
        assert count == 0, table
    assert len(neighbor.get(f"/pets/{neighbor.pet_id}/feed").json()["items"]) == 1


def test_failed_withdrawal_is_resumed(
    member: Member,
    work: Callable[..., int],
    db: Session,
    storage: LocalStorage,
    monkeypatch: pytest.MonkeyPatch,
):
    user_id = uuid.UUID(member.get("/me").json()["id"])
    _reauth(member)
    member.post("/me/withdrawal", {"confirm": True})
    with monkeypatch.context() as patch:
        patch.setattr(LocalStorage, "delete_folder", lambda *_: 1 / 0)
        work()
    assert db.get(User, user_id) is not None
    resume_failed(db)
    db.commit()
    work()
    db.expire_all()
    assert db.scalar(select(User.id).where(User.id == user_id)) is None


def test_reauth_of_another_member_is_refused(new_member: Callable[..., Member]):
    first, second = new_member(), new_member()
    _reauth(first)
    second.client.cookies.set(
        "reauth_token", first.client.cookies["reauth_token"], path="/api/v1/me"
    )
    assert second.post("/me/withdrawal", {"confirm": True}).status_code == 401
