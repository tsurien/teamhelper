"""활동 목록·수정·삭제, 홈 요약, 사진 목록·수정·삭제 테스트."""

import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.clock import today_kst
from app.core.models import Job
from app.core.storage import LocalStorage
from app.feed.models import Photo
from tests.conftest import Member
from tests.test_feed import PARK, _send, work

__all__ = ["work"]


@pytest.fixture(autouse=True)
def no_leftover_jobs(db: Session) -> None:
    db.execute(update(Job).where(Job.status.in_(["queued", "running"])).values(status="failed"))
    db.commit()


def _walk(member: Member, text: str = "산책했어") -> dict[str, Any]:
    member.say(member.talk(), text)
    return member.get(f"/pets/{member.pet_id}/activities").json()["items"][0]


def _activity(member: Member, activity_id: str) -> str:
    return f"/pets/{member.pet_id}/activities/{activity_id}"


def test_activity_list_filter_and_pages(member: Member):
    member.say(member.talk(), "산책했어")
    member.say(member.talk(), "어제 병원 다녀왔어")
    member.say(member.talk(), "미용했어")
    path = f"/pets/{member.pet_id}/activities"
    first = member.get(path, limit=2).json()
    second = member.get(path, limit=2, cursor=first["next_cursor"]).json()
    kinds = [row["activity_type"] for row in first["items"] + second["items"]]
    assert kinds == ["grooming", "walk", "vet"] and second["next_cursor"] is None
    only = member.get(path, activity_type="vet").json()["items"]
    assert [row["activity_type"] for row in only] == ["vet"]
    assert member.get(path, activity_type="swim").status_code == 400
    today = today_kst().isoformat()
    assert len(member.get(path, date_from=today).json()["items"]) == 2


def test_edit_activity_keeps_posts(member: Member):
    activity = _walk(member)
    path = _activity(member, activity["id"])
    yesterday = (today_kst() - timedelta(days=1)).isoformat()
    body = {"title": "아침 산책", "occurred_on": yesterday, "occurred_time": "07:30"}
    changed = member.send("PATCH", path, json=body).json()
    assert (changed["title"], changed["occurred_on"]) == ("아침 산책", yesterday)
    assert (changed["date_source"], changed["occurred_time"]) == ("user", "07:30")
    assert changed["feed_posts"] == activity["feed_posts"] != []
    assert member.get(path).json() == changed
    cleared = member.send("PATCH", path, json={"occurred_time": None}).json()
    assert cleared["occurred_time"] is None and cleared["title"] == "아침 산책"
    for wrong in ({"title": " "}, {"title": None}, {"occurred_time": "25:00"}):
        assert member.send("PATCH", path, json=wrong).status_code == 400
    future = (today_kst() + timedelta(days=1)).isoformat()
    assert member.send("PATCH", path, json={"occurred_on": future}).status_code == 400


def test_delete_activity_keeps_post(member: Member, new_member: Callable[..., Member]):
    activity = _walk(member)
    path = _activity(member, activity["id"])
    other = new_member()
    for method in ("GET", "PATCH", "DELETE"):
        assert other.send(method, path, json={}).status_code == 404
        assert other.send(method, _activity(other, activity["id"]), json={}).status_code == 404
    assert member.send("DELETE", path).status_code == 204
    assert member.get(path).status_code == 404
    post = member.get(f"/pets/{member.pet_id}/feed").json()["items"][0]
    assert post["content"] == "산책했어" and post["activity"] is None


def test_home_summary(member: Member, new_member: Callable[..., Member]):
    empty = member.get(f"/pets/{member.pet_id}/home").json()
    assert len(empty) == 5 and all(value == [] for value in empty.values())
    for _ in range(5):
        member.say(member.talk(), "산책했어")
    member.say(member.talk(), "기침했어")
    home = member.get(f"/pets/{member.pet_id}/home").json()
    assert (len(home["recent_posts"]), len(home["recent_activities"])) == (4, 4)
    assert len(home["recent_health_notes"]) == 1
    assert new_member().get(f"/pets/{member.pet_id}/home").status_code == 404


def test_photo_list_edit_delete(
    member: Member,
    work: Callable[..., int],
    db: Session,
    storage: LocalStorage,
    new_member: Callable[..., Member],
):
    photos = f"/pets/{member.pet_id}/photos"
    _send(member, [PARK, PARK, PARK], "산책했어")
    assert member.get(photos).json()["items"] == []  # 저장 전 사진은 목록에 없다.
    work()
    post = member.get(f"/pets/{member.pet_id}/feed").json()["items"][0]
    ids = [photo["id"] for photo in post["photos"]]
    page = member.get(photos, limit=2).json()
    rest = member.get(photos, limit=2, cursor=page["next_cursor"]).json()["items"]
    assert {row["id"] for row in page["items"] + rest} == set(ids)
    month = member.get(f"/pets/{member.pet_id}/feed/months").json()["items"]
    assert month == [{"month": post["activity_date"][:7], "post_count": 1, "photo_count": 3}]

    first = f"{photos}/{ids[0]}"
    body = {"comment": "첫눈", "taken_on": "2026-01-02"}
    edited = member.send("PATCH", first, json=body).json()
    assert (edited["comment"], edited["taken_source"]) == ("첫눈", "user")
    cleared = member.send("PATCH", first, json={"taken_on": None}).json()
    assert (cleared["comment"], cleared["taken_source"]) == ("첫눈", None)
    assert member.send("PATCH", first, json={"comment": "가" * 201}).status_code == 400
    assert new_member().send("DELETE", first).status_code == 404

    keys = db.execute(
        select(Photo.storage_key, Photo.thumbnail_key).where(Photo.id == uuid.UUID(ids[0]))
    ).one()
    assert member.send("DELETE", first).status_code == 204
    work()
    for key in keys:
        with pytest.raises(FileNotFoundError):
            storage.read(key)
    left = member.get(f"/pets/{member.pet_id}/feed-posts/{post['id']}").json()
    assert [(row["id"], row["position"]) for row in left["photos"]] == [(ids[1], 1), (ids[2], 2)]
    for photo_id in ids[1:]:
        assert member.send("DELETE", f"{photos}/{photo_id}").status_code == 204
    text_only = member.get(f"/pets/{member.pet_id}/feed-posts/{post['id']}").json()
    assert text_only["photos"] == [] and text_only["content"] == "산책했어"


def test_deleting_last_photo_without_text_deletes_post(member: Member, work: Callable[..., int]):
    _send(member, [PARK])
    work()
    post = member.get(f"/pets/{member.pet_id}/feed").json()["items"][0]
    path = f"/pets/{member.pet_id}/photos/{post['photos'][0]['id']}"
    assert member.send("DELETE", path).status_code == 204
    assert member.get(f"/pets/{member.pet_id}/feed").json()["items"] == []
