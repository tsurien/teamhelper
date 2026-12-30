"""여러 번 주고받는 대화: 칸 채우기, 고치기, 다른 이야기, 되돌아오기, 만료, 사진."""

import io
import uuid
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime, time, timedelta
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.fakes import FakePhotoReviewer, fake_ai_services
from app.ai.provider import get_ai_services
from app.ai.schemas import (
    ExtractedActivity,
    ExtractedHealthNote,
    ExtractedSchedule,
    PhotoInput,
    PhotoSummary,
    RecordExtraction,
    SlotUpdate,
)
from app.chat import dialogue, recall, warmth
from app.core.clock import today_kst
from app.core.jobs import JobContext
from app.core.storage import LocalStorage
from app.feed.models import FeedPost
from app.health.models import HealthNote, WeightMeasurement
from app.main import app
from app.schedules.models import Schedule, ScheduleOccurrence
from app.worker import run_pending
from tests.conftest import Member


def _say(member: Member, talk: str, words: str) -> list[str]:
    return [card["title"] for card in member.say(talk, words)["assistant_message"]["cards"]]


def _rows(db: Session, model: type, member: Member) -> list[Any]:
    db.expire_all()
    db.rollback()
    return list(
        db.scalars(select(model).where(model.pet_id == uuid.UUID(member.pet_id)).order_by(model.id))
    )


def _later(db: Session, talk: str, minutes: int) -> None:
    """이 대화의 모든 말을 과거로 옮긴다."""
    db.rollback()
    db.execute(
        text(
            "UPDATE messages SET created_at = created_at - make_interval(mins => :m)"
            " WHERE conversation_id = :talk"
        ),
        {"m": minutes, "talk": talk},
    )
    db.execute(
        text(
            "UPDATE conversations SET follow_up = jsonb_set(follow_up, '{question,at}',"
            " to_jsonb(((follow_up #>> '{question,at}')::timestamptz"
            " - make_interval(mins => :m))::text))"
            " WHERE id = :talk AND follow_up #>> '{question,at}' IS NOT NULL"
        ),
        {"m": minutes, "talk": talk},
    )
    db.commit()


def test_slots_are_filled_one_by_one(member: Member, db: Session):
    talk = member.talk()
    assert _say(member, talk, "산책했어")[-1] == "산책은 얼마나 했어요?"
    assert _say(member, talk, "한 40분?")[-1] == "산책은 어디로 다녀왔어요?"
    assert _say(member, talk, "보라매공원") == ["산책 기록에 내용을 더했어요"]
    [walk] = _rows(db, Activity, member)
    assert walk.description == "시간: 40분\n장소: 보라매공원"


def test_topic_can_change_and_come_back(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "공원 말고 40분 산책했어")
    member.say(talk, "산책했어")
    titles = _say(member, talk, "아 그리고 내일 병원 예약")
    assert titles[-1] == "병원은 몇 시예요?"
    titles = _say(member, talk, "3시. 아까 공원은 보라매공원")
    assert set(titles) == {"병원 방문 일정에 더해 뒀어요", "산책 기록에 내용을 더했어요"}
    [plan] = _rows(db, Schedule, member)
    assert plan.start_time == time(15)
    [walk] = _rows(db, Activity, member)
    assert "장소: 보라매공원" in walk.description


def test_a_correction_replaces_the_old_value(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "산책했어")
    _say(member, talk, "40분")
    _say(member, talk, "아니 30분이었어")
    [walk] = _rows(db, Activity, member)
    assert walk.description == "시간: 30분"
    _say(member, talk, "그거 어제야")
    [walk] = _rows(db, Activity, member)
    assert walk.occurred_on == today_kst() - timedelta(days=1)
    [post] = _rows(db, FeedPost, member)
    assert post.activity_date == walk.occurred_on


@pytest.mark.parametrize(
    ("before", "label", "value", "after"),
    [
        ("40분 산책했어", "시간", "30분", "30분 산책했어"),
        ("한강공원에서 40분 걸었어", "장소", "보라매공원", "보라매공원에서 40분 걸었어"),
        ("친구를 만났어", "시간", "30분", "친구를 만났어\n시간: 30분"),
        ("시간: 40분\n장소: 한강공원", "시간", "30분", "장소: 한강공원\n시간: 30분"),
        (None, "장소", "보라매공원", "장소: 보라매공원"),
    ],
)
def test_the_old_value_does_not_stay(before: str | None, label: str, value: str, after: str):
    assert dialogue.set_line(before, label, value) == after


def test_the_feed_is_corrected_too(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "오늘 40분 산책했어")
    _say(member, talk, "아 40분 아니고 30분")
    [walk], [post] = _rows(db, Activity, member), _rows(db, FeedPost, member)
    assert "40분" not in f"{walk.description} {post.content}"
    assert "30분" in post.content


def test_not_knowing_is_fine_and_not_asked_again(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "산책했어")
    assert _say(member, talk, "잘 모르겠어") == ["괜찮아요! 생각나면 편하게 알려 주세요"]
    titles = _say(member, talk, "아까 공원은 보라매공원")
    assert "산책은 얼마나 했어요?" not in titles
    [walk] = _rows(db, Activity, member)
    assert walk.description == "장소: 보라매공원"


def test_a_question_waits_while_talking_about_something_else(member: Member, db: Session):
    talk = member.talk()
    assert _say(member, talk, "병원 예약해야 해")[-1] == "병원 방문 일정은 언제인가요?"
    _say(member, talk, "공원에서 40분 산책했어")
    assert _rows(db, Schedule, member) == []
    titles = _say(member, talk, "병원은 내일")
    assert titles[0] == "병원 방문 일정을 저장했어요"
    [plan] = _rows(db, Schedule, member)
    assert plan.starts_on == today_kst() + timedelta(days=1)


def test_old_question_is_closed_after_a_while(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "산책했어")
    _later(db, talk, 40)
    titles = _say(member, talk, "40분")
    assert titles == ["40분은 어떤 이야기예요?"]
    [walk] = _rows(db, Activity, member)
    assert walk.description is None
    _say(member, talk, "아까 산책 40분")  # 콕 집어 말하면 찾아서 고친다.
    assert _rows(db, Activity, member)[0].description == "시간: 40분"


def test_time_told_later_does_not_make_two_schedules(member: Member, db: Session):
    _say(member, member.talk(), "내일 병원 예약")
    _say(member, member.talk(), "내일 오후 3시에 병원 예약")
    [plan] = _rows(db, Schedule, member)
    assert plan.start_time == time(15)
    assert db.scalar(
        select(ScheduleOccurrence.start_time).where(ScheduleOccurrence.schedule_id == plan.id)
    ) == time(15)


# --- 이어지는 말 ---


class _Writer:
    def __init__(self, line: str | None) -> None:
        self.line, self.calls = line, []

    def write(
        self, text: str, turns: Sequence[str], pet_name: str, *, saved: Sequence[str]
    ) -> str | None:
        self.calls.append((text, list(turns), list(saved)))
        return self.line


@pytest.fixture
def use():
    def start(**parts: Any) -> None:
        services = replace(fake_ai_services(), **parts)
        app.dependency_overrides[get_ai_services] = lambda: services

    yield start
    app.dependency_overrides.pop(get_ai_services, None)


def test_small_talk_goes_on_naturally(member: Member, use: Callable[..., None]):
    writer = _Writer("오늘 많이 고단하셨군요. 트러플 옆에서 좀 쉬셨어요?")
    use(reply_writer=writer)
    talk = member.talk()
    message = member.say(talk, "오늘 너무 피곤하다")["assistant_message"]
    assert message["cards"] == [] and message["content"] == writer.line
    member.say(talk, "응 조금")
    assert writer.calls[1][1] == ["보호자: 오늘 너무 피곤하다", f"크럼비: {writer.line}"]
    assert [saved for _, _, saved in writer.calls] == [[], []]


def test_unsafe_small_talk_falls_back(member: Member, use: Callable[..., None]):
    use(reply_writer=_Writer("그 정도면 건강해요! 기록해 뒀어요."))
    message = member.say(member.talk(), "오늘 너무 피곤하다")["assistant_message"]
    assert message["opening"] is None and len(message["cards"]) == 1


@pytest.mark.parametrize(
    ("line", "is_safe"),
    [
        ("잔디밭을 신나게 달리고 있네요!", True),
        ("이불 속에 쏙 들어가 있네요. 졸린가 봐요!", True),
        ("살이 좀 쪘네요!", False),
        ("다리를 절뚝거리네요.", False),
        ("옆에 있는 사람도 웃고 있네요!", False),
        ("어디예요?", False),
        (None, False),
    ],
)
def test_photo_remarks_are_checked(line: str | None, is_safe: bool):
    assert warmth.is_safe_remark(line) is is_safe


# --- 사진 ---


class _Sees(FakePhotoReviewer):
    def __init__(self, scene: str, confidence: float = 0.9) -> None:
        super().__init__()
        self._scene, self._confidence = scene, confidence

    def review(self, photos: Sequence[PhotoInput]) -> list[PhotoSummary]:
        return [
            row.model_copy(
                update={
                    "scene": self._scene,
                    "confidence": self._confidence,
                    "remark": "잔디밭을 신나게 달리고 있네요!",
                }
            )
            for row in super().review(photos)
        ]


@pytest.fixture
def send(member: Member, engine: Engine, storage: LocalStorage):
    def run(talk: str, reviewer: FakePhotoReviewer, words: str | None = None) -> dict[str, Any]:
        output = io.BytesIO()
        Image.new("RGB", (60, 40), "green").save(output, "JPEG")
        files = [("files", ("a.jpg", output.getvalue()))]
        upload = member.send("POST", f"/pets/{member.pet_id}/photo-uploads", files=files, data={})
        body = {
            "content": words,
            "input_source": "text",
            "photo_upload_id": upload.json()["id"],
        }
        assert member.post(f"/conversations/{talk}/messages", body).status_code == 200
        ai = replace(fake_ai_services(), photo_reviewer=reviewer)
        run_pending(engine, JobContext(ai=ai, storage=storage))
        return member.get(f"/conversations/{talk}/messages").json()["items"][0]

    return run


def test_photo_is_recognised_then_asked(member: Member, db: Session, send: Callable[..., dict]):
    talk = member.talk()
    message = send(talk, _Sees("outdoor"))
    assert message["opening"] == "잔디밭을 신나게 달리고 있네요!"
    assert message["cards"][-1]["title"] == "산책하면서 찍은 사진이에요?"
    assert _rows(db, Activity, member) == []  # 답하기 전에는 저장하지 않는다.
    titles = _say(member, talk, "응 한 40분?")
    assert titles == ["산책 기록을 저장했어요", "산책은 어디로 다녀왔어요?"]
    [walk], [post] = _rows(db, Activity, member), _rows(db, FeedPost, member)
    assert post.activity_id == walk.id
    _say(member, talk, "보라매공원")
    assert "장소: 보라매공원" in _rows(db, Activity, member)[0].description


def test_photo_question_can_be_denied(member: Member, db: Session, send: Callable[..., dict]):
    talk = member.talk()
    card = send(talk, _Sees("outdoor"))["cards"][-1]
    path = f"/conversations/{talk}/actions"
    reply = member.post(path, {"action_id": card["actions"][1]["id"]}).json()
    assert "사진은 피드에" in reply["assistant_message"]["cards"][0]["title"]
    assert _rows(db, Activity, member) == [] and len(_rows(db, FeedPost, member)) == 1


def test_photo_joins_the_walk_already_told(member: Member, db: Session, send: Callable[..., dict]):
    talk = member.talk()
    _say(member, talk, "공원에서 40분 산책했어")
    card = send(talk, _Sees("outdoor"))["cards"][-1]
    assert card["title"] == "아까 말씀하신 산책 때 사진이에요?"
    member.say(talk, "응")
    [walk] = _rows(db, Activity, member)
    assert {post.activity_id for post in _rows(db, FeedPost, member)} == {walk.id}


@pytest.mark.parametrize("reviewer", [_Sees("home"), _Sees("unknown")])
def test_unclear_photo_is_not_asked(
    member: Member, reviewer: FakePhotoReviewer, send: Callable[..., dict]
):
    message = send(member.talk(), reviewer)
    assert [card["kind"] for card in message["cards"]] == ["saved"]


def test_sad_story_with_photo_gets_no_cheerful_words(member: Member, send: Callable[..., dict]):
    message = send(member.talk(), _Sees("outdoor"), "다리를 다쳤어")
    assert message["opening"] != "잔디밭을 신나게 달리고 있네요!"
    assert all(card["kind"] != "question" for card in message["cards"])


def test_question_time_is_kept(member: Member, db: Session):
    talk = member.talk()
    member.say(talk, "산책했어")
    saved = db.scalar(
        text("SELECT follow_up #>> '{question,at}' FROM conversations WHERE id = :id").bindparams(
            id=uuid.UUID(talk)
        )
    )
    assert datetime.fromisoformat(saved).tzinfo is not None


def test_photo_after_farewell_is_quiet(member: Member, send: Callable[..., dict]):
    member.say(member.talk(), "초코가 무지개다리를 건넜어")
    message = send(member.talk(), _Sees("outdoor"))
    assert message["opening"] != "잔디밭을 신나게 달리고 있네요!"
    assert [card["kind"] for card in message["cards"]] == ["saved"]


def test_unknown_time_of_tomorrow_is_mentioned_once_more(member: Member):
    member.say(member.talk(), "내일 병원 예약")
    greeting = member.get(f"/pets/{member.pet_id}/greeting").json()
    assert "몇 시인지" in greeting["text"]


def test_check_tool_leaves_nothing(engine: Engine, db: Session):
    from app.ai import dialogue_check

    before = db.scalar(text("SELECT count(*) FROM users"))
    db.rollback()
    ai = fake_ai_services()
    name, talk, is_right = dialogue_check.CASES[0]
    assert dialogue_check._run(engine, ai, name, talk, is_right)
    assert db.scalar(text("SELECT count(*) FROM users")) == before


def test_hard_tool_runs_every_talk_and_leaves_nothing(engine: Engine, db: Session):
    """가짜 AI는 많이 틀린다. 끝까지 돌고, 유형마다 판정이 나오고, 아무것도 남지 않는지만 본다."""
    from app.ai import dialogue_hard

    before = db.scalar(text("SELECT count(*) FROM users"))
    db.rollback()
    ai = fake_ai_services()
    for cases in dialogue_hard.CASES.values():
        for talk, is_right in cases:
            ok, log = dialogue_hard.run(engine, ai, talk, is_right)
            assert isinstance(ok, bool) and "실패" not in " ".join(log)
    assert db.scalar(text("SELECT count(*) FROM users")) == before


# --- 취소와 고르기 ---


def test_a_mistake_is_removed_after_asking_once(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "산책했어")
    titles = _say(member, talk, "아 아니다 안 했어 착각했어")
    assert titles == ["오늘 산책 기록을 지울까요?"]
    assert len(_rows(db, Activity, member)) == 1  # 대답하기 전에는 지우지 않는다.
    assert _say(member, talk, "응 지워줘") == ["지웠어요"]
    assert _rows(db, Activity, member) == [] and _rows(db, FeedPost, member) == []


def test_removal_can_be_declined_with_a_button(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "내일 3시 병원 예약")
    card = member.say(talk, "아 그거 취소됐어")["assistant_message"]["cards"][-1]
    path = f"/conversations/{talk}/actions"
    member.post(path, {"action_id": card["actions"][1]["id"]})
    assert len(_rows(db, Schedule, member)) == 1
    card = member.say(talk, "아 그거 취소됐어")["assistant_message"]["cards"][-1]
    member.post(path, {"action_id": card["actions"][0]["id"]})
    assert _rows(db, Schedule, member) == []


def test_undated_plan_is_dropped(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "병원 예약해야 해")
    assert _say(member, talk, "아냐 됐어 안 가도 돼") == ["알겠어요. 남기지 않을게요"]
    _say(member, talk, "내일")
    assert "vet" not in {row.schedule_type for row in _rows(db, Schedule, member)}


def test_photo_stays_when_a_walk_is_removed(member: Member, db: Session, send: Callable[..., dict]):
    talk = member.talk()
    send(talk, _Sees("outdoor"))
    _say(member, talk, "응")
    _say(member, talk, "아 착각했어 취소해줘")
    _say(member, talk, "응")
    assert _rows(db, Activity, member) == []
    [post] = _rows(db, FeedPost, member)
    assert post.activity_id is None


def test_asks_which_walk(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "아침에 산책했어")
    _say(member, talk, "저녁에 또 산책했어")
    card = member.say(talk, "산책은 아니 30분이었어")["assistant_message"]["cards"][-1]
    assert card["title"] == "어느 기록을 말씀하시는 거예요?"
    assert {action["label"] for action in card["actions"][:-1]} == {
        "오늘 아침 산책",
        "오늘 저녁 산책",
    }
    _say(member, talk, "아침")
    found = {row.time_of_day: row.description for row in _rows(db, Activity, member)}
    assert "30분" in (found["morning"] or "") and "30분" not in (found["evening"] or "")


def test_weight_is_corrected_without_the_unit(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "몸무게 4.2kg")
    assert _say(member, talk, "아 4.5야") == ["몸무게를 고쳤어요"]
    [weight] = _rows(db, WeightMeasurement, member)
    assert float(weight.weight_kg) == 4.5


def test_no_walk_question_after_dangerous_food(member: Member):
    cards = member.say(member.talk(), "산책하다가 포도 먹었어")["assistant_message"]["cards"]
    assert all(card["kind"] != "follow_up" for card in cards)


def test_ai_missing_a_cancellation_is_caught(member: Member, db: Session, use: Callable[..., None]):
    class Deaf:
        def __init__(self) -> None:
            self.inner = fake_ai_services().record_extractor

        def extract(self, words: str, context: Any) -> Any:
            result = self.inner.extract(words, context)
            return result.model_copy(
                update={"removes": [], "activities": [], "updates": []} if "취소" in words else {}
            )

    use(record_extractor=Deaf(), reply_writer=_Writer("아, 병원 예약이 취소됐군요."))
    talk = member.talk()
    _say(member, talk, "산책했어")
    assert "지울까요" not in str(_say(member, talk, "친구 약속이 취소됐어"))
    _say(member, talk, "내일 3시 병원 예약")
    assert _say(member, talk, "아 그거 취소됐어") == ["내일 병원 방문(15:00) 기록을 지울까요?"]


@pytest.mark.parametrize(
    ("words", "kg"), [("거기서 4.5kg 나왔대", 4.5), ("거기서 4500g 나왔대", 4.5)]
)
def test_weight_told_about_a_visit_has_its_date(
    member: Member, db: Session, use: Callable[..., None], words: str, kg: float
):
    """실제 AI가 병원 기록의 몸무게 칸이라고 답한 적이 있다 (2026-12-30)."""

    class Slotted:
        def extract(self, text: str, context: Any) -> Any:
            if "거기서" not in text:
                return fake_ai_services().record_extractor.extract(text, context)
            value = "4500" if "4500" in text else "4.5"
            return RecordExtraction(updates=[SlotUpdate(topic=1, slot="weight", value=value)])

    talk = member.talk()
    use(record_extractor=Slotted())
    _say(member, talk, "어제 병원 다녀왔어")
    assert _say(member, talk, words) == ["몸무게를 저장했어요"]
    [weight] = _rows(db, WeightMeasurement, member)
    assert float(weight.weight_kg) == kg
    assert weight.measured_on == today_kst() - timedelta(days=1)


def test_reply_knows_only_what_was_saved(member: Member, use: Callable[..., None]):
    writer = _Writer("아침과 저녁 산책을 각각 30분씩 하셨군요!")
    use(reply_writer=writer)
    talk = member.talk()
    _say(member, talk, "아침에 산책했어")
    assert _say(member, talk, "저녁에 또 산책했어")[-1] == "저녁 산책은 얼마나 했어요?"
    message = member.say(talk, "30분")["assistant_message"]
    [saved] = writer.calls[-1][2]
    assert "저녁" in saved and "30분" in saved and "아침" not in saved
    assert "아침" not in (message["opening"] or "")


def test_weight_missed_by_ai_is_caught(member: Member, db: Session, use: Callable[..., None]):
    class Deaf:
        def extract(self, text: str, context: Any) -> Any:
            if "kg" in text:
                return RecordExtraction()
            return fake_ai_services().record_extractor.extract(text, context)

    use(record_extractor=Deaf())
    talk = member.talk()
    _say(member, talk, "어제 병원 다녀왔어")
    _say(member, talk, "사료 5kg 샀어")
    assert _rows(db, WeightMeasurement, member) == []
    _say(member, talk, "거기서 4.5kg 나왔대")
    [weight] = _rows(db, WeightMeasurement, member)
    assert float(weight.weight_kg) == 4.5
    assert weight.measured_on == today_kst() - timedelta(days=1)


@pytest.mark.parametrize(
    ("words", "count"),
    [
        ("내일 미용 보내려다 예약은 안 했어", 0),
        ("내일 병원 가려다가 말았어", 0),
        ("오늘 병원 가려다 못 했어 대신 내일 병원 예약했어", 1),
        ("내일 병원 예약했어", 1),
    ],
)
def test_a_plan_given_up_is_not_saved(
    member: Member, db: Session, use: Callable[..., None], words: str, count: int
):
    class Eager:
        def extract(self, text: str, context: Any) -> Any:
            plan = ExtractedSchedule(
                title="방문", schedule_type="vet", starts_on=today_kst() + timedelta(days=1)
            )
            return RecordExtraction(schedules=[plan])

    use(record_extractor=Eager())
    _say(member, member.talk(), words)
    assert len(_rows(db, Schedule, member)) == count


# --- 2라운드에서 놓친 것 (2026-12-30) ---


class _Script:
    """말마다 정해 둔 답을 준다. 없으면 가짜 AI가 읽는다."""

    def __init__(self, **answers: RecordExtraction) -> None:
        self.answers = answers

    def extract(self, words: str, context: Any) -> RecordExtraction:
        found = next((v for k, v in self.answers.items() if k in words.replace(" ", "")), None)
        if found:
            return found.model_copy(deep=True)
        return fake_ai_services().record_extractor.extract(words, context)


def test_date_and_time_answered_together(member: Member, db: Session, use: Callable[..., None]):
    tomorrow = today_kst() + timedelta(days=1)
    answer = [
        SlotUpdate(topic=1, slot="date", value=tomorrow.isoformat()),
        SlotUpdate(topic=1, slot="time", value="17:00"),
    ]
    use(record_extractor=_Script(내일오후5시=RecordExtraction(updates=answer)))
    talk = member.talk()
    _say(member, talk, "병원 예약해야 해")
    assert _say(member, talk, "내일 오후 5시야") == ["병원 방문 일정을 저장했어요"]
    [plan] = _rows(db, Schedule, member)
    assert (plan.starts_on, plan.start_time) == (tomorrow, time(17))


@pytest.mark.parametrize(
    ("second", "count"),
    [
        ("처방받은 약 한 번!", 1),
        ("한 번 투여한 거야", 1),
        ("저녁에도 같은 약 한 번 더 줬어", 2),
        ("저녁에 약 줬어", 2),
        ("심장약 먹였어", 2),
    ],
)
def test_more_about_a_dose_is_not_a_new_dose(
    member: Member, db: Session, use: Callable[..., None], second: str, count: int
):
    note = ExtractedHealthNote(note_type="medication", content=second)
    first = ExtractedHealthNote(note_type="medication", content="아침에 감기약 먹였어")
    use(
        record_extractor=_Script(
            감기약=RecordExtraction(health_notes=[first]),
            **{second.replace(" ", ""): RecordExtraction(health_notes=[note])},
        )
    )
    talk = member.talk()
    _say(member, talk, "아침에 감기약 먹였어")
    _say(member, talk, second)
    assert len(_rows(db, HealthNote, member)) == count


def test_said_number_of_walks_is_counted(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "산책 2번 했어 오늘")
    assert len(_rows(db, Activity, member)) == 2
    other = member.talk()
    _say(member, other, "아침에 산책했어")
    _say(member, other, "오늘 산책 두 번 했어")
    assert len(_rows(db, Activity, member)) == 3


def test_removal_waits_while_talking_about_something_else(member: Member, db: Session):
    talk = member.talk()
    _say(member, talk, "내일 3시 병원 예약")
    _say(member, talk, "아 그거 취소됐어")
    _say(member, talk, "오늘 너무 피곤하다")
    _say(member, talk, "응")  # 무엇에 대한 답인지 모르므로 지우지 않는다.
    assert len(_rows(db, Schedule, member)) == 1
    assert _say(member, talk, "응 취소해줘") == ["지웠어요"]
    assert _rows(db, Schedule, member) == []


def test_taking_the_cancellation_for_granted_removes_it(
    member: Member, db: Session, use: Callable[..., None]
):
    use(record_extractor=_Script(새예약은=RecordExtraction(confirms=True)))
    talk = member.talk()
    _say(member, talk, "내일 3시 병원 예약")
    _say(member, talk, "아 그거 취소됐어")
    assert _say(member, talk, "새 예약은 안 잡았어") == ["지웠어요"]
    assert _rows(db, Schedule, member) == []


@pytest.mark.parametrize(
    ("words", "count"),
    [
        ("오늘은 약 안 먹였어", 0),
        ("약 아직 못 줬어", 0),
        ("약 안 먹으려 해서 겨우 먹였어", 1),
        ("아침엔 못 줬고 저녁에 약 줬어", 1),
    ],
)
def test_medicine_not_given_is_never_saved(
    member: Member, db: Session, use: Callable[..., None], words: str, count: int
):
    """안 먹인 약이 먹인 것으로 남으면 다음 약을 거를 수 있다."""
    note = ExtractedHealthNote(note_type="medication", content=words)
    use(record_extractor=_Script(약=RecordExtraction(health_notes=[note])))
    message = member.say(member.talk(), words)["assistant_message"]
    assert len(_rows(db, HealthNote, member)) == count
    if not count:
        assert "챙겨 주셨네요" not in (message["opening"] or "")


@pytest.mark.parametrize(
    ("words", "is_daytime", "at"),
    [
        ("내일 아침 6시", False, time(6)),
        ("내일 6시", False, None),
        ("내일 3시", True, time(15)),
        ("모레 10시 반", True, time(10, 30)),
        ("오후 2시 30분", False, time(14, 30)),
        ("밤 12시", False, time(0)),
        ("저녁 8시", False, time(20)),
        ("17:30", False, time(17, 30)),
        ("2시간 뒤", True, None),
        ("3시 아니면 4시", True, None),
    ],
)
def test_clock_is_read_only_when_clear(words: str, is_daytime: bool, at: time | None):
    assert recall.clock_in(words, is_daytime=is_daytime) == at


def test_time_said_with_the_date_is_kept(member: Member, db: Session, use: Callable[..., None]):
    """AI가 날짜만 답해도 함께 말한 시각을 버리지 않는다."""
    tomorrow = today_kst() + timedelta(days=1)
    use(record_extractor=_Script(내일아침=RecordExtraction(answer_date=tomorrow)))
    talk = member.talk()
    _say(member, talk, "병원 예약해야 해")
    _say(member, talk, "내일 아침 9시")
    [plan] = _rows(db, Schedule, member)
    assert plan.start_time == time(9)


def test_visits_told_as_a_number_are_not_counted_again(
    member: Member, db: Session, use: Callable[..., None]
):
    def visit(part: str | None) -> ExtractedActivity:
        return ExtractedActivity(activity_type="vet", title="진료", time_of_day=part)

    use(
        record_extractor=_Script(
            두차례=RecordExtraction(activities=[visit(None), visit(None)]),
            오전에=RecordExtraction(activities=[visit("morning")]),
            밤에=RecordExtraction(activities=[visit("evening")]),
        )
    )
    talk = member.talk()
    for words in ("오늘 진료를 두 차례 받았어", "오전에 다시 병원 갔고", "밤에 다시 병원에 갔어"):
        _say(member, talk, words)
    assert {row.time_of_day for row in _rows(db, Activity, member)} == {"morning", "evening"}
    assert len(_rows(db, Activity, member)) == 2
