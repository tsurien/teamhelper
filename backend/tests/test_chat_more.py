"""챗봇 일정 등록, 카드 버튼, 이어 묻기, 검색, 지난 대화, 음성 키 테스트."""

import io
from collections.abc import Callable
from dataclasses import replace
from datetime import date, time, timedelta
from typing import Any

import httpx
import pytest
from PIL import Image
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai import korean_rules as rules
from app.ai.fakes import FakeRecordExtractor, fake_ai_services
from app.ai.provider import get_ai_services
from app.ai.schemas import ExtractedActivity, ExtractedSchedule, RecordContext, RecordExtraction
from app.chat import voice
from app.core.clock import today_kst
from app.core.config import get_settings
from app.core.jobs import JobContext
from app.core.models import Job
from app.core.schemas import SearchConditions
from app.core.storage import LocalStorage
from app.feed.images import clean_image
from app.health.models import HealthNote
from app.main import app
from app.schedules.models import Schedule
from app.worker import run_pending
from tests.conftest import Member

TODAY = date(2026, 12, 22)  # 화요일


def _cards(reply: dict[str, Any]) -> list[dict[str, Any]]:
    return reply["assistant_message"]["cards"]


def _details(card: dict[str, Any]) -> dict[str, str]:
    return {item["label"]: item["value"] for item in card["details"]}


def _schedules(db: Session, member: Member) -> list[Schedule]:
    db.rollback()
    return list(
        db.scalars(select(Schedule).where(Schedule.pet_id == member.pet_id).order_by(Schedule.id))
    )


# --- 가짜 AI의 낱말 규칙 ---


@pytest.mark.parametrize(
    ("text", "starts_on", "start_time", "rrule"),
    [
        ("내일 오후 3시에 병원 가야 해", date(2026, 12, 23), time(15), None),
        ("다음 주 화요일 재진 예약했어", date(2026, 12, 29), None, None),
        ("1월 19일 미용 예약", date(2027, 1, 19), None, None),
        ("매월 10일 심장사상충 약", TODAY, None, "FREQ=MONTHLY;BYMONTHDAY=10"),
        ("매주 화, 목요일 산책", TODAY, None, "FREQ=WEEKLY;BYDAY=TU,TH"),
        ("2주마다 목욕시켜야 해", TODAY, None, "FREQ=WEEKLY;INTERVAL=2"),
        ("병원 예약해야 하는데 알려줘", None, None, None),
    ],
)
def test_rules_read_schedules(
    text: str, starts_on: date | None, start_time: time | None, rrule: str | None
):
    [found] = rules.find_schedules(text, TODAY)
    assert (found.starts_on, found.start_time, found.rrule) == (starts_on, start_time, rrule)


@pytest.mark.parametrize("text", ["오늘 산책했어", "어제 병원 다녀왔어", "내일 병원 가야 해?"])
def test_rules_ignore_what_is_done_or_asked(text: str):
    assert rules.find_schedules(text, TODAY) == []


def test_twice_a_day_for_a_week_is_two_schedules():
    found = rules.find_schedules("일주일 동안 아침 8시, 저녁 8시에 약 먹여야 해", TODAY)
    assert [item.start_time for item in found] == [time(8), time(20)]
    assert {(item.rrule, item.ends_on) for item in found} == {("FREQ=DAILY", date(2026, 12, 28))}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "작년 여름 바다 사진 찾아줘",
            SearchConditions(
                date_from=date(2025, 6, 1), date_to=date(2025, 8, 31), keywords=["바다"]
            ),
        ),
        (
            "12월 공원에서 산책한 사진 보여줘",
            SearchConditions(
                date_from=date(2026, 12, 1),
                date_to=date(2026, 12, 31),
                activity_types=["walk"],
                keywords=["공원"],
            ),
        ),
    ],
)
def test_rules_read_search_conditions(text: str, expected: SearchConditions):
    found = rules.search_conditions(text, TODAY)
    assert (found.date_from, found.date_to) == (expected.date_from, expected.date_to)
    assert found.activity_types == expected.activity_types
    assert expected.keywords[0] in found.keywords


# --- 일정 저장 ---


def test_schedule_is_saved_from_chat(member: Member, db: Session):
    reply = member.say(member.talk(), "내일 오후 3시에 병원 가야 해")
    [card], [row] = _cards(reply), _schedules(db, member)
    tomorrow = today_kst() + timedelta(days=1)
    assert (row.schedule_type, row.starts_on, row.start_time) == ("vet", tomorrow, time(15))
    assert card["target"] == {"type": "schedule", "id": str(row.id), "date": tomorrow.isoformat()}
    details = _details(card)
    assert details["시각"] == "15:00" and details["알림"] == "당일 오전 6시 (앱)"
    assert (
        member.get(f"/pets/{member.pet_id}/home").json()["upcoming_occurrences"][0]["title"]
        == "병원 방문"
    )
    assert member.get(f"/pets/{member.pet_id}/activities").json()["items"] == []


def test_walk_schedule_has_no_reminder(member: Member):
    [card] = _cards(member.say(member.talk(), "내일 산책할 거야"))
    assert _details(card)["알림"].startswith("보내지 않음")


def test_past_and_future_in_one_message(member: Member, db: Session):
    reply = member.say(member.talk(), "오늘 병원 다녀왔어. 다음 주 화요일에 재진 예약했어.")
    kinds = [card["target"]["type"] for card in _cards(reply) if card["kind"] == "saved"]
    assert kinds == ["activity", "schedule"]


def test_date_is_asked_and_answered(member: Member, db: Session):
    talk = member.talk()
    asked = member.say(talk, "병원 예약해야 하는데 알려줘")
    assert asked["conversation_state"] == "awaiting_clarification"
    assert _cards(asked)[0]["kind"] == "question" and not _schedules(db, member)
    answered = member.say(talk, "모레")
    assert answered["conversation_state"] == "idle"
    assert _schedules(db, member)[0].starts_on == today_kst() + timedelta(days=2)


def _use(extraction: RecordExtraction, monkeypatch: pytest.MonkeyPatch) -> None:
    services = fake_ai_services()
    monkeypatch.setattr(services.record_extractor, "extract", lambda *_: extraction)
    app.dependency_overrides[get_ai_services] = lambda: services


@pytest.mark.parametrize(
    "values",
    [
        {"rrule": "FREQ=HOURLY"},
        {"rrule": "엉터리"},
        {"starts_on": date(2020, 1, 1)},
        {"rrule": "FREQ=DAILY", "ends_on": date(2020, 1, 1)},
    ],
)
def test_wrong_ai_schedule_is_not_saved(
    values: dict[str, Any], member: Member, db: Session, monkeypatch: pytest.MonkeyPatch
):
    item = ExtractedSchedule(title="약", schedule_type="medication", **values)
    _use(RecordExtraction(schedules=[item]), monkeypatch)
    assert [card["kind"] for card in _cards(member.say(member.talk(), "약"))] == ["notice"]
    assert not _schedules(db, member)


def test_future_activity_becomes_a_schedule(
    member: Member, db: Session, monkeypatch: pytest.MonkeyPatch
):
    day = today_kst() + timedelta(days=3)
    item = ExtractedActivity(activity_type="grooming", title="미용", occurred_on=day)
    _use(RecordExtraction(activities=[item]), monkeypatch)
    member.say(member.talk(), "미용")
    assert [(row.schedule_type, row.starts_on) for row in _schedules(db, member)] == [
        ("grooming", day)
    ]


# --- 카드 버튼 ---


def _press(member: Member, talk: str, action: str):
    return member.post(f"/conversations/{talk}/actions", {"action_id": action})


def test_unit_button_saves_weight_once(member: Member):
    talk = member.talk()
    actions = {
        item["label"]: item["id"] for item in _cards(member.say(talk, "초코 4.5"))[0]["actions"]
    }
    assert list(actions) == ["kg", "g", "취소"]
    reply = _press(member, talk, actions["kg"]).json()
    assert reply["conversation_state"] == "idle" and reply["user_message"]["content"] == "kg"
    weights = member.get(f"/pets/{member.pet_id}/weights").json()["items"]
    assert [item["weight_kg"] for item in weights] == [4.5]
    again = _press(member, talk, actions["kg"])
    assert again.status_code == 409 and again.json()["error"]["code"] == "action_expired"


def test_button_of_an_old_question_is_expired(member: Member):
    talk = member.talk()
    old = _cards(member.say(talk, "초코 4.5"))[0]["actions"][0]["id"]
    member.say(talk, "초코 4.8")
    assert _press(member, talk, old).status_code == 409


def test_cancel_saves_nothing(member: Member, new_member: Callable[..., Member]):
    talk = member.talk()
    cancel = _cards(member.say(talk, "초코 4.5"))[0]["actions"][-1]["id"]
    assert _press(new_member(), talk, cancel).status_code == 404
    assert _press(member, talk, cancel).json()["conversation_state"] == "idle"
    assert member.get(f"/pets/{member.pet_id}/weights").json()["items"] == []


# --- 이어 묻기와 안내 ---


def test_symptom_answer_is_added_to_note(member: Member, db: Session):
    talk = member.talk()
    reply = member.say(talk, "초코가 산책 다녀와서 기침을 두 번 했어")
    assert [card["title"] for card in _cards(reply)] == [
        "산책 기록을 저장했어요",
        "건강 메모를 저장했어요",
        "언제부터 그랬어요?",
    ]
    [card] = _cards(member.say(talk, "오늘 저녁이 처음이야"))
    assert card["title"] == "건강 메모에 내용을 더했어요"
    notes = db.scalars(select(HealthNote).where(HealthNote.pet_id == member.pet_id)).all()
    assert len(notes) == 1 and notes[0].content.endswith("오늘 저녁이 처음이야")


@pytest.mark.parametrize("text", ["지난 여행 사진으로 앨범 만들어줘", "앨범 만들고 싶어"])
def test_album_request_opens_the_album_screen(member: Member, text: str):
    (card,) = _cards(member.say(member.talk(), text))
    assert card["kind"] == "notice"
    assert card["actions"] == [{"id": "open_album", "label": "앨범 만들러 가기"}]


def test_making_an_album_is_kept_as_a_record(member: Member):
    (card, *_) = _cards(member.say(member.talk(), "오늘 엄마랑 앨범 만들었어"))
    assert card["kind"] == "saved"


def test_walk_place_is_asked_when_only_the_door_was_mentioned(member: Member):
    text = "첫 산책했어. 현관에서 안 나가려고 해서 10분이나 달랬어"
    assert _cards(member.say(member.talk(), text))[-1]["title"] == "산책은 어디로 다녀왔어요?"


def test_dose_question_is_sent_to_the_vet(member: Member):
    [card] = _cards(member.say(member.talk(), "그럼 약을 조금 더 먹여도 돼?"))
    assert card["kind"] == "notice" and "동물병원" in card["body"]


def test_everyday_line_becomes_a_post_with_tags(member: Member):
    [card] = _cards(member.say(member.talk(), "문 열었더니 초코가 먼저 현관에 앉아 있었어"))
    assert card["title"] == "피드에 저장했어요"
    [post] = member.get(f"/pets/{member.pet_id}/feed").json()["items"]
    assert post["tags"] == ["현관"]


# --- 검색 ---


def _search(member: Member, **body: Any) -> dict[str, Any]:
    response = member.post(f"/pets/{member.pet_id}/feed-searches", body)
    assert response.status_code == 200, response.text
    return response.json()


def test_search_in_chat_continues(member: Member):
    talk = member.talk()
    for text in ("공원에서 30분 산책했어", "바다에서 1시간 산책했어", "오늘 미용했어"):
        member.say(talk, text)
    first = _cards(member.say(talk, "산책한 사진 찾아줘"))[0]
    assert first["kind"] == "search_results" and len(first["post_ids"]) == 2
    second = _cards(member.say(talk, "그중에 바다만 보여줘"))[0]
    assert len(second["post_ids"]) == 1
    detail = member.get(f"/conversations/{talk}").json()
    assert detail["search_conditions"]["activity_types"] == ["walk"]
    assert detail["search_post_ids"] == second["post_ids"]
    path = f"/pets/{member.pet_id}/feed-posts/{second['post_ids'][0]}"
    member.send("DELETE", path, params={"delete_activity": "true"})
    assert member.get(f"/conversations/{talk}").json()["search_post_ids"] == []


def test_feed_search(member: Member, new_member: Callable[..., Member]):
    talk = member.talk()
    member.say(talk, "공원에서 30분 산책했어")
    member.say(talk, "100% 신나게 미용했어")
    found = _search(member, query="공원 산책 사진")
    assert len(found["items"]) == 1 and found["conditions"]["activity_types"] == ["walk"]
    assert len(_search(member, conditions={"keywords": ["0%"]})["items"]) == 1
    assert (
        _search(member, conditions={"keywords": ["%"], "activity_types": ["walk"]})["items"] == []
    )
    page = _search(member, conditions={}, limit=1)
    assert len(_search(member, conditions={}, limit=1, cursor=page["next_cursor"])["items"]) == 1
    assert member.post(f"/pets/{member.pet_id}/feed-searches", {}).status_code == 400
    other = new_member().post(f"/pets/{member.pet_id}/feed-searches", {"query": "산책"})
    assert other.status_code == 404


def test_post_can_be_linked_to_an_activity(member: Member, new_member: Callable[..., Member]):
    talk = member.talk()
    member.say(talk, "산책했어")
    member.say(talk, "미용했어")
    pet = f"/pets/{member.pet_id}"
    post = member.get(f"{pet}/feed").json()["items"][0]
    walk = member.get(f"{pet}/activities", activity_type="walk").json()["items"][0]
    path = f"{pet}/feed-posts/{post['id']}/activity"
    linked = member.send("PUT", path, json={"activity_id": walk["id"]}).json()
    assert linked["activity"]["id"] == walk["id"]
    assert len(member.get(f"{pet}/activities").json()["items"]) == 2
    stranger = new_member()
    stranger.say(stranger.talk(), "산책했어")
    theirs = stranger.get(f"/pets/{stranger.pet_id}/activities").json()["items"][0]["id"]
    assert member.send("PUT", path, json={"activity_id": theirs}).status_code == 404
    assert member.send("DELETE", path).status_code == 204
    assert member.get(f"{pet}/feed-posts/{post['id']}").json()["activity"] is None


# --- 지난 대화 ---


def test_past_conversations(member: Member, new_member: Callable[..., Member]):
    first, second = member.talk(), member.talk()
    member.talk()  # 메시지를 보내지 않은 대화는 목록에 없다.
    member.say(first, "산책했어")
    member.say(second, "미용했어")
    page = member.get("/conversations", limit=1).json()
    rest = member.get("/conversations", limit=1, cursor=page["next_cursor"]).json()
    assert [page["items"][0]["id"], rest["items"][0]["id"]] == [second, first]
    assert rest["next_cursor"] is None
    detail = member.get(f"/conversations/{first}").json()
    assert detail["search_conditions"] is None and detail["search_post_ids"] == []
    other = new_member()
    assert other.get(f"/conversations/{first}").status_code == 404
    assert other.send("DELETE", f"/conversations/{first}").status_code == 404
    assert member.send("DELETE", f"/conversations/{first}").status_code == 204
    assert member.get(f"/conversations/{first}/messages").status_code == 404
    assert len(member.get(f"/pets/{member.pet_id}/activities").json()["items"]) == 2


# --- 음성 키 ---


def test_voice_key(
    member: Member, new_member: Callable[..., Member], settings_env: pytest.MonkeyPatch
):
    path = f"/pets/{member.pet_id}/voice-sessions"
    assert member.post(path).json()["error"]["code"] == "ai_unavailable"

    settings_env.setenv("OPENAI_API_KEY", "sk-secret")
    get_settings.cache_clear()
    calls: list[dict[str, Any]] = []

    def post(url: str, **request: Any) -> httpx.Response:
        calls.append(request)
        body = {"value": "ek_test", "expires_at": 1_800_000_000}
        return httpx.Response(200, json=body, request=httpx.Request("POST", url))

    settings_env.setattr(voice.httpx, "post", post)
    response = member.post(path)
    assert response.status_code == 201 and response.json()["client_secret"] == "ek_test"
    assert response.headers["Cache-Control"] == "no-store" and "sk-secret" not in response.text
    transcription = calls[0]["json"]["session"]["audio"]["input"]["transcription"]
    assert transcription["model"] == response.json()["model"] == "gpt-live-transcribe"
    assert new_member().post(path).status_code == 404

    member.post(path)
    member.post(path)
    limited = member.post(path)
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) <= 61

    settings_env.setattr(voice, "_issued", {})
    settings_env.setattr(
        voice.httpx, "post", lambda *_, **__: (_ for _ in ()).throw(httpx.ReadTimeout("x"))
    )
    assert member.post(path).status_code == 504


# --- 촬영일 ---


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2025:07:01 10:20:30", date(2025, 7, 1)),
        ("2999:01:01 00:00:00", None),
        ("0000:00:00", None),
    ],
)
def test_taken_date_is_read_from_photo(text: str, expected: date | None):
    exif = Image.Exif()
    exif.get_ifd(0x8769)[0x9003] = text
    output = io.BytesIO()
    Image.new("RGB", (20, 20)).save(output, "JPEG", exif=exif)
    cleaned = clean_image(output.getvalue())
    assert cleaned.taken_on == expected
    assert not Image.open(io.BytesIO(cleaned.original)).getexif()


# --- 등록된 이름과 다른 이름 ---


def _named(new_member: Callable[..., Member], name: str) -> Member:
    member = new_member(with_pet=False)
    body = {"name": name, "species": "dog", "age_value": 2, "age_unit": "year"}
    member.pet_id = member.post("/pets", body).json()["id"]
    return member


def _saved_counts(db: Session, member: Member) -> tuple[int, int]:
    db.expire_all()
    activities = db.scalars(select(Activity).where(Activity.pet_id == member.pet_id)).all()
    weights = member.get(f"/pets/{member.pet_id}/weights").json()["items"]
    return len(activities), len(weights)


_OTHER = "초코 오늘 30분 산책했고 몸무게 4.5kg이야"


def test_other_name_is_asked_before_saving(new_member: Callable[..., Member], db: Session):
    member = _named(new_member, "트러플")
    talk = member.talk()
    reply = member.say(talk, _OTHER)
    [card] = _cards(reply)
    assert card["title"] == "말씀하신 초코가 트러플인가요?"
    assert card["body"].startswith("등록된 아이는 트러플이에요.")
    labels = [item["label"] for item in card["actions"]]
    assert labels == ["네, 트러플 맞아요", "아니요, 다른 아이예요"]
    assert reply["conversation_state"] == "awaiting_clarification"
    assert _saved_counts(db, member) == (0, 0)

    yes = _press(member, talk, card["actions"][0]["id"])
    assert yes.status_code == 200, yes.text
    assert _saved_counts(db, member) == (1, 1)
    activity = db.scalars(select(Activity).where(Activity.pet_id == member.pet_id)).one()
    assert activity.raw_text == _OTHER


@pytest.mark.parametrize(("answer", "count"), [("응", 1), ("네 맞아요!", 1), ("아니요", 0)])
def test_other_name_can_be_answered_in_words(
    new_member: Callable[..., Member], db: Session, answer: str, count: int
):
    member = _named(new_member, "트러플")
    talk = member.talk()
    member.say(talk, _OTHER)
    assert member.say(talk, answer)["conversation_state"] == "idle"
    assert _saved_counts(db, member) == (count, count)


@pytest.mark.parametrize("name", [None, "플이", "트러플이", "트 러플"])
def test_same_pet_is_saved_without_asking(
    new_member: Callable[..., Member], db: Session, name: str | None
):
    member = _named(new_member, "트러플")

    class Extractor:
        def extract(self, text: str, context: RecordContext) -> RecordExtraction:
            walk = ExtractedActivity(activity_type="walk", title="산책", other_name=name)
            return RecordExtraction(activities=[walk])

    app.dependency_overrides[get_ai_services] = lambda: replace(
        fake_ai_services(), record_extractor=Extractor()
    )
    try:
        assert _cards(member.say(member.talk(), "산책했어"))[0]["kind"] == "saved"
    finally:
        del app.dependency_overrides[get_ai_services]
    assert _saved_counts(db, member)[0] == 1


def test_another_pet_is_not_saved(new_member: Callable[..., Member], db: Session):
    member = _named(new_member, "트러플")
    talk = member.talk()
    [card] = _cards(member.say(talk, _OTHER))
    [notice] = _cards(_press(member, talk, card["actions"][1]["id"]).json())
    assert notice["body"] == "지금은 등록한 트러플의 기록만 남길 수 있어요."
    # 새 대화에서도 다시 묻지 않고 저장하지 않는다.
    [again] = _cards(member.say(member.talk(), _OTHER))
    assert (again["kind"], again["title"]) == ("notice", "초코 이야기는 저장하지 않았어요")
    assert _saved_counts(db, member) == (0, 0)


def test_answered_name_is_remembered_in_new_conversations(
    new_member: Callable[..., Member], db: Session
):
    member = _named(new_member, "트러플")
    talk = member.talk()
    member.say(talk, "초코 산책했어")
    member.say(talk, "응")
    cards = _cards(member.say(member.talk(), "초코 몸무게 4.5kg이야"))
    assert [card["kind"] for card in cards] == ["saved"]
    # 잘못 답했으면 말로 바로잡는다.
    member.say(talk, "초코는 트러플 아니야")
    assert _cards(member.say(talk, "초코 산책했어"))[0]["kind"] == "notice"
    assert _saved_counts(db, member) == (1, 1)


def test_unanswered_name_is_asked_once_per_conversation(new_member: Callable[..., Member]):
    member = _named(new_member, "트러플")
    talk = member.talk()
    assert _cards(member.say(talk, "초코 산책했어"))[0]["kind"] == "question"
    [card] = _cards(member.say(talk, "초코 미용했어"))
    assert card["kind"] == "notice" and "초코는 트러플이야" in card["body"]
    member.say(talk, "초코는 트러플이야")
    assert _cards(member.say(talk, "초코 미용했어"))[0]["kind"] == "saved"
    other = _named(new_member, "트러플")
    assert _cards(other.say(other.talk(), "초코 산책했어"))[0]["kind"] == "question"


def test_friends_pet_is_neither_asked_nor_saved(new_member: Callable[..., Member], db: Session):
    member = _named(new_member, "트러플")
    talk = member.talk()
    [card] = _cards(member.say(talk, "친구 강아지 초코 산책했고 4.5kg이래"))
    assert card["kind"] == "notice"
    assert _cards(member.say(talk, "초코 미용했어"))[0]["kind"] == "notice"
    assert _saved_counts(db, member) == (0, 0)
    assert _cards(member.say(talk, "친구 강아지랑 산책했어"))[0]["kind"] == "saved"


def test_own_record_is_saved_with_others_in_one_message(
    new_member: Callable[..., Member], db: Session
):
    member = _named(new_member, "트러플")
    talk = member.talk()
    reply = member.say(talk, "트러플 산책했어. 초코 몸무게 4.5kg이야. 콩이 미용했어")
    assert [card["kind"] for card in _cards(reply)] == ["saved", "question"]
    assert _saved_counts(db, member) == (1, 0)
    # 모르는 이름이 둘이면 하나씩 묻는다.
    yes = _press(member, talk, _cards(reply)[1]["actions"][0]["id"]).json()
    assert [card["kind"] for card in _cards(yes)] == ["notice", "saved", "question"]
    assert _cards(yes)[2]["title"] == "말씀하신 콩이가 트러플인가요?"
    member.say(talk, "응")
    assert _saved_counts(db, member) == (2, 1)
    talk = member.talk()
    assert _cards(member.say(talk, "얘는 트러플이야"))[0]["kind"] == "notice"
    kinds = [card["kind"] for card in _cards(member.say(talk, "친구 강아지가 포도 먹었어"))]
    assert kinds == ["warning"]


def test_food_warning_is_not_held_with_the_other_name(new_member: Callable[..., Member]):
    member = _named(new_member, "트러플")
    kinds = [
        card["kind"] for card in _cards(member.say(member.talk(), "콩이가 산책하다 포도 먹었어"))
    ]
    assert kinds == ["warning", "question"]


def test_food_with_a_common_pet_name_is_not_a_pet(new_member: Callable[..., Member]):
    member = _named(new_member, "트러플")
    cards = _cards(member.say(member.talk(), "두부 조금 먹고 산책했어"))
    assert cards[0]["kind"] == "saved"


@pytest.mark.parametrize("answer_first", [True, False])
def test_other_name_with_photos_becomes_one_post(
    answer_first: bool,
    new_member: Callable[..., Member],
    db: Session,
    engine: Engine,
    storage: LocalStorage,
):
    member = _named(new_member, "트러플")
    db.execute(update(Job).where(Job.status.in_(["queued", "running"])).values(status="failed"))
    db.commit()
    image = io.BytesIO()
    Image.new("RGB", (64, 32), "white").save(image, "JPEG")
    files = [("files", ("0.jpg", image.getvalue()))]
    upload = member.send("POST", f"/pets/{member.pet_id}/photo-uploads", files=files).json()
    talk = member.talk()
    body = {"content": _OTHER, "input_source": "text", "photo_upload_id": upload["id"]}
    reply = member.post(f"/conversations/{talk}/messages", body)
    assert reply.status_code == 200, reply.text
    assert [card["kind"] for card in _cards(reply.json())] == ["photo_review", "question"]
    assert _saved_counts(db, member) == (0, 0)

    # 사진 처리보다 먼저 답하든 나중에 답하든 게시물은 하나이고 활동이 연결된다.
    context = JobContext(ai=fake_ai_services(), storage=storage)
    if answer_first:
        member.say(talk, "응")
        run_pending(engine, context)
    else:
        run_pending(engine, context)
        member.say(talk, "응")
    assert _saved_counts(db, member) == (1, 1)
    [post] = member.get(f"/pets/{member.pet_id}/feed").json()["items"]
    assert (len(post["photos"]), post["content"]) == (1, _OTHER)
    assert post["activity"] is not None


def _forgetful_ai() -> Any:
    """이름을 알려 주지 않는 AI."""

    class Extractor:
        def extract(self, text: str, context: RecordContext) -> RecordExtraction:
            walk = ExtractedActivity(activity_type="walk", title="산책")
            return RecordExtraction(activities=[walk])

    return lambda: replace(fake_ai_services(), record_extractor=Extractor())


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("첫눈이 와서 초코랑 공원에 놀러왔어", "question"),
        ("첫눈이 내려서 공원에 초코를 데려왔어", "question"),
        ("콩이하고 산책했어", "question"),
        ("초코 데리고 산책 다녀왔어", "question"),
        ("트러플이 초코랑 산책했어", "saved"),
        ("우리 강아지가 초코랑 산책했어", "saved"),
        ("친구 초코랑 산책했어", "saved"),
        ("엄마랑 공원에 놀러왔어", "saved"),
        ("산책하고 쿠키를 샀어", "saved"),
        ("초코 간식 먹고 산책했어", "saved"),
        ("초코우유 사러 산책 다녀왔어", "saved"),
        ("오늘 공원에서 산책했어", "saved"),
    ],
)
def test_name_is_found_even_if_the_ai_misses_it(
    text: str, kind: str, new_member: Callable[..., Member]
):
    member = _named(new_member, "트러플")
    app.dependency_overrides[get_ai_services] = _forgetful_ai()
    try:
        assert _cards(member.say(member.talk(), text))[0]["kind"] == kind
    finally:
        del app.dependency_overrides[get_ai_services]


def test_name_said_before_is_found_without_the_ai(new_member: Callable[..., Member], db: Session):
    member = _named(new_member, "트러플")
    talk = member.talk()
    member.say(talk, "보리 산책했어")
    member.say(talk, "응")
    app.dependency_overrides[get_ai_services] = _forgetful_ai()
    try:
        assert _cards(member.say(talk, "보리랑 공원에 놀러왔어"))[0]["kind"] == "saved"
    finally:
        del app.dependency_overrides[get_ai_services]
    assert _saved_counts(db, member)[0] == 1  # 방금 말한 산책의 장소를 더한 것이다.


def test_hospital_booking_is_not_medicine():
    context = RecordContext(today=date(2026, 12, 22), pet_name="초코", species="dog")
    [item] = FakeRecordExtractor().extract("내일 오후 3시에 병원 예약", context).schedules
    assert (item.schedule_type, item.title) == ("vet", "병원 방문")
