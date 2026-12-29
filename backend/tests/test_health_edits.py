"""건강 프로필 저장, 몸무게·메모·진료 기록 수정·삭제, 건강기록 PDF 테스트."""

import io
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pytest
from pypdf import PdfReader

from app.core.clock import today_kst
from tests.conftest import Member

VISIT = {
    "visited_on": "2026-11-15",
    "hospital_name": "튼튼동물병원",
    "visit_type": "consultation",
    "summary": "기관지염 진료",
    "document_type": "diagnosis",
    "items": [{"category": "prescription", "name": "기침약", "value": "1", "unit": "정"}],
}


def _path(member: Member, *parts: str) -> str:
    return "/".join((f"/pets/{member.pet_id}", *parts))


def _items(member: Member, kind: str) -> list[dict[str, Any]]:
    return member.get(_path(member, kind)).json()["items"]


def _visit(member: Member, **changes: Any) -> dict[str, Any]:
    response = member.post(_path(member, "medical-visits"), VISIT | changes)
    assert response.status_code == 201, response.text
    return response.json()


def test_profile_missing_and_none_are_different(member: Member, new_member: Callable[..., Member]):
    path = _path(member, "health-profile")
    assert set(member.get(path).json().values()) == {None}
    body = {"is_neutered": True, "allergy_status": "exists", "allergy_note": "닭고기"}
    saved = member.send("PUT", path, json=body).json()
    assert saved == body | {"condition_status": None, "condition_note": None}
    assert member.get(path).json() == saved
    replaced = member.send("PUT", path, json={"condition_status": "none"}).json()
    assert (replaced["is_neutered"], replaced["condition_status"]) == (None, "none")
    for wrong in (
        {"allergy_status": "exists"},
        {"allergy_status": "none", "allergy_note": "닭"},
        {"condition_note": "심장"},
        {"allergy_status": "exists", "allergy_note": "가" * 201},
    ):
        assert member.send("PUT", path, json=wrong).status_code == 400
    assert new_member().get(path).status_code == 404


def test_weight_cannot_move_onto_another_day(member: Member, new_member: Callable[..., Member]):
    member.say(member.talk(), "어제 몸무게 4.1kg")
    member.say(member.talk(), "몸무게 4.2kg")
    old, new = _items(member, "weights")
    path = _path(member, "weights", old["id"])
    conflict = member.send("PATCH", path, json={"measured_on": new["measured_on"]})
    assert conflict.json()["error"]["code"] == "weight_date_conflict"
    earlier = (today_kst() - timedelta(days=9)).isoformat()
    body = {"measured_on": earlier, "weight_kg": 4.05}
    changed = member.send("PATCH", path, json=body).json()
    assert (changed["measured_on"], changed["weight_kg"]) == (earlier, 4.05)
    for wrong in ({"weight_kg": 0}, {"weight_kg": None}, {"weight_kg": 150.5}):
        assert member.send("PATCH", path, json=wrong).status_code == 400
    assert new_member().send("DELETE", path).status_code == 404
    assert member.send("DELETE", path).status_code == 204
    assert [row["id"] for row in _items(member, "weights")] == [new["id"]]


def test_note_can_be_linked_to_visit(member: Member, new_member: Callable[..., Member]):
    member.say(member.talk(), "기침했어")
    note, visit = _items(member, "health-notes")[0], _visit(member)
    path = _path(member, "health-notes", note["id"])
    linked = member.send("PATCH", path, json={"medical_visit_id": visit["id"]}).json()
    assert linked["medical_visit_id"] == visit["id"] and linked["content"] == note["content"]
    other = new_member()
    foreign = _visit(other)["id"]
    refused = member.send("PATCH", path, json={"medical_visit_id": foreign})
    assert refused.status_code == 404
    assert member.send("PATCH", path, json={"content": ""}).status_code == 400

    kept = _path(member, "medical-visits", visit["id"])
    assert member.send("DELETE", kept, params={"delete_activity": False}).status_code == 204
    assert _items(member, "health-notes")[0]["medical_visit_id"] is None
    assert member.send("DELETE", path).status_code == 204
    assert _items(member, "health-notes") == []


def test_edit_visit_keeps_activity_date(member: Member):
    visit = _visit(member)
    path = _path(member, "medical-visits", visit["id"])
    body = {"visited_on": "2026-11-20", "hospital_name": None, "items": []}
    changed = member.send("PATCH", path, json=body).json()
    assert (changed["visited_on"], changed["hospital_name"], changed["items"]) == (
        "2026-11-20",
        None,
        [],
    )
    assert changed["activity"]["date"] == "2026-11-15"
    assert changed["summary"] == visit["summary"]
    assert member.send("PATCH", path, json={"summary": None}).status_code == 400


@pytest.mark.parametrize(("delete_activity", "left"), [(True, 0), (False, 1)])
def test_deleting_visit_asks_about_activity(member: Member, delete_activity: bool, left: int):
    path = _path(member, "medical-visits", _visit(member)["id"])
    refused = member.send("DELETE", path)
    assert refused.json()["error"]["code"] == "activity_delete_choice_required"
    params = {"delete_activity": delete_activity}
    assert member.send("DELETE", path, params=params).status_code == 204
    assert len(_items(member, "activities")) == left


def test_activity_used_by_another_visit_is_kept(member: Member):
    first = _visit(member)
    activity_id = first["activity"]["id"]
    choice = {"visit_choice": "same_visit", "activity_id": activity_id}
    _visit(member, summary="같은 날 검사", acknowledge_duplicate=True, **choice)
    path = _path(member, "medical-visits", first["id"])
    member.send("DELETE", path, params={"delete_activity": True})
    assert [row["id"] for row in _items(member, "activities")] == [activity_id]


def test_health_report(member: Member, new_member: Callable[..., Member]):
    path = _path(member, "health-report")
    today = today_kst()
    period = {"date_from": "2026-11-01", "date_to": today.isoformat()}
    assert member.get(path, **period).json()["error"]["code"] == "no_health_records"
    _visit(member, summary="기관지염 <진료> & 처방")
    member.say(member.talk(), "어제 몸무게 4.1kg")
    member.say(member.talk(), "몸무게 4.2kg")
    member.say(member.talk(), "기침했어 😢")
    response = member.get(path, **period)
    assert response.headers["content-type"] == "application/pdf"
    text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(response.content)).pages)
    for expected in ("초코의 건강기록", "튼튼동물병원", "<진료> & 처방", "4.2kg", "기침했어"):
        assert expected in text
    tomorrow = (today + timedelta(days=1)).isoformat()
    assert member.get(path, date_from="2026-11-01", date_to=tomorrow).status_code == 400
    assert member.get(path, date_from="2026-11-02", date_to="2026-11-01").status_code == 400
    assert new_member().get(path, **period).status_code == 404
