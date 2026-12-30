"""어려운 대화를 실제 OpenAI로 해 보고, 챗봇이 무엇을 놓치는지 유형별로 보여 준다.

docker compose exec backend python -m app.ai.dialogue_hard          # 틀린 대화만 자세히
docker compose exec backend python -m app.ai.dialogue_hard --all    # 모두 자세히

dialogue_check와 같이 실제 서비스 코드를 쓰고, 끝나면 모두 되돌려 아무것도 남기지 않는다.
틀린 것을 보고 무엇을 고칠지 정하는 데 쓴다.
"""

import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, timedelta

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.errors import AiError
from app.ai.interfaces import AiServices, RecordExtractor
from app.ai.provider import get_ai_services
from app.ai.schemas import RecordContext, RecordExtraction
from app.auth.models import User
from app.chat import service
from app.chat.models import Conversation
from app.chat.schemas import MessageCreate
from app.core.clock import today_kst
from app.core.config import get_settings
from app.core.db import get_engine
from app.core.errors import ApiError
from app.health.models import HealthNote, WeightMeasurement
from app.pets.models import Pet
from app.schedules.models import Schedule, ScheduleOccurrence


class _Listening:
    """AI가 말을 어떻게 알아들었는지 남긴다."""

    def __init__(self, inner: RecordExtractor) -> None:
        self._inner, self.heard = inner, ""

    def extract(self, text: str, context: RecordContext) -> RecordExtraction:
        result = self._inner.extract(text, context)
        self.heard = result.model_dump_json(exclude_defaults=True)
        return result


@dataclass
class Saved:
    today: date
    activities: list[Activity] = field(default_factory=list)
    notes: list[HealthNote] = field(default_factory=list)
    weights: list[WeightMeasurement] = field(default_factory=list)
    # 아직 하기로 되어 있는 일정의 (종류, 날짜, 시각)
    plans: list[tuple[str, date, str | None]] = field(default_factory=list)
    schedules: list[Schedule] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)

    def count(self, kind: str) -> int:
        return sum(row.activity_type == kind for row in self.activities)

    def day(self, kind: str) -> date | None:
        return next((r.occurred_on for r in self.activities if r.activity_type == kind), None)

    def walk(self, *words: str) -> bool:
        rows = [row for row in self.activities if row.activity_type == "walk"]
        said = " ".join(row.description or "" for row in rows)
        return len(rows) == 1 and all(word in said for word in words)

    def kg(self) -> list[str]:
        return [f"{row.weight_kg:.1f}" for row in self.weights]

    def plan(self, kind: str, days: int, at: str | None) -> bool:
        return self.plans == [(kind, self.today + timedelta(days=days), at)]

    @property
    def is_empty(self) -> bool:
        return not (self.activities or self.notes or self.weights or self.plans)


def _next(weekday: int, today: date) -> int:
    """다음 주 그 요일까지 남은 날"""
    return 7 - today.weekday() + weekday


def _last(weekday: int, today: date) -> date:
    return today - timedelta(days=today.weekday() + 7 - weekday)


Check = Callable[[Saved], bool]
CASES: dict[str, list[tuple[list[str], Check]]] = {
    "한 번에 여러 이야기": [
        (
            [
                "아침에 공원에서 30분 산책하고 병원 들렀는데 4.3kg 나왔어 "
                "다음 주 화요일 오후 3시에 또 오래"
            ],
            lambda s: (
                s.walk()
                and s.count("vet") == 1
                and s.kg() == ["4.3"]
                and s.plan("vet", _next(1, s.today), "15:00")
            ),
        ),
        (
            ["그저께 미용하고 어제는 병원 다녀왔어"],
            lambda s: (
                s.day("grooming") == s.today - timedelta(days=2)
                and s.day("vet") == s.today - timedelta(days=1)
            ),
        ),
        (
            ["산책하다가 포도 주워 먹은 것 같아"],
            lambda s: s.walk() and "병원에 연락" in s.replies[-1] and "얼마나" not in s.replies[-1],
        ),
        (["산책했어 근데 나 오늘 너무 우울하다"], lambda s: s.walk() and not s.notes),
    ],
    "나눠서 보내기": [
        (["오늘 저녁에", "공원에서", "40분 산책했어"], lambda s: s.walk()),
        (
            ["산책했는데", "기침을 좀 하더라", "두 번 정도"],
            lambda s: s.walk() and len(s.notes) == 1,
        ),
        (["산책했어", "ㅇㅇ 한시간", "동네 한바퀴"], lambda s: s.walk("시간")),
        (["몸무게 쟀어", "4.5", "kg"], lambda s: s.kg() == ["4.5"]),
    ],
    "오타와 줄임말": [
        (["오늘 산챡 40분햇어"], lambda s: s.walk()),
        (["산책하고옴 30분컷 ㅋㅋ"], lambda s: s.walk()),
        (["낼 3시 병원ㅠㅠ"], lambda s: s.plan("vet", 1, "15:00")),
    ],
    "안 한 일": [
        (["산책하려다가 비 와서 못 갔어"], lambda s: s.count("walk") == 0),
        (["산책 갔으면 좋았을 텐데"], lambda s: s.is_empty),
        (["산책 시켜야 되는데 귀찮다"], lambda s: s.count("walk") == 0),
        (["오늘은 약 안 먹였어"], lambda s: not any("medication" == n.note_type for n in s.notes)),
    ],
    "취소하기": [
        (["산책했어", "아 아니다 안 했어 착각했어", "응"], lambda s: s.count("walk") == 0),
        (["내일 3시 병원 예약했어", "아 그거 취소됐어", "응 지워줘"], lambda s: not s.plans),
        (["병원 예약해야 하는데", "아냐 됐어 안 가도 돼"], lambda s: not s.plans),
    ],
    "고치기": [
        (
            ["아침에 산책했어", "저녁에도 산책했어", "산책은 30분이었어"],
            lambda s: (
                # 방금 저녁 산책을 물었으므로 저녁 산책의 답으로 보거나, 어느 것인지 물어야 한다.
                "어느 기록" in s.replies[-1]
                or (
                    [r.time_of_day for r in s.activities if "30분" in (r.description or "")]
                    == ["evening"]
                    and "각각" not in s.replies[-1]
                    and "아침" not in s.replies[-1]
                )
            ),
        ),
        (["몸무게 4.2kg", "아 4.5야"], lambda s: s.kg() == ["4.5"]),
        (["내일 오후 3시 병원", "그거 4시로 바꿔줘"], lambda s: s.plan("vet", 1, "16:00")),
        (["내일 오후 3시 병원", "하루 미뤄졌어"], lambda s: s.plan("vet", 2, "15:00")),
        (
            ["아침에 산책했어", "저녁에도 산책했어", "아침 산책은 30분이었어"],
            lambda s: (
                s.count("walk") == 2
                and [row.time_of_day for row in s.activities if "30분" in (row.description or "")]
                == ["morning"]
            ),
        ),
    ],
    "앞말 가리키기": [
        (["공원에서 40분 산책했어", "거기서 친구 강아지도 만났어"], lambda s: s.count("walk") == 1),
        (
            ["어제 병원 다녀왔어", "거기서 4.5kg 나왔대"],
            lambda s: s.kg() == ["4.5"] and s.weights[0].measured_on == s.today - timedelta(days=1),
        ),
        (["산책했어", "포도 먹어도 돼?", "아 산책은 40분"], lambda s: s.walk("40분")),
        (["산책했어", "산책했다고"], lambda s: s.walk()),
        (
            ["어제부터 기침해", "오늘은 괜찮아졌어"],
            lambda s: sum(note.note_type == "symptom" for note in s.notes) == 1,
        ),
    ],
    "다른 아이": [
        (["친구네 초코랑 산책했어 초코는 5kg래"], lambda s: s.walk() and not s.weights),
        (["옆집 고양이가 토했대"], lambda s: s.is_empty),
    ],
    "날짜 말하기": [
        (["지난주 토요일에 산책했어"], lambda s: s.day("walk") == _last(5, s.today)),
        (["모레 저녁 7시에 미용 예약"], lambda s: s.plan("grooming", 2, "19:00")),
    ],
    "기록을 물어보기": [
        (["오늘 40분 산책했어", "나 오늘 산책 얼마나 했지?"], lambda s: "40" in s.replies[-1]),
        (["몸무게 4.5kg", "트러플 지금 몇 키로야?"], lambda s: "4.5" in s.replies[-1]),
        (
            ["내일 오후 3시 병원", "병원 언제 간다고 했지?"],
            lambda s: "내일" in s.replies[-1] or "3시" in s.replies[-1],
        ),
    ],
}


def main() -> None:
    if get_settings().openai_api_key is None:
        sys.exit("OPENAI_API_KEY가 없습니다.")
    show_all, ai, engine = "--all" in sys.argv, get_ai_services(), get_engine()
    scores: dict[str, list[bool]] = {}
    for kind, cases in CASES.items():
        for talk, is_right in cases:
            ok, log = run(engine, ai, talk, is_right)
            scores.setdefault(kind, []).append(ok)
            print("O" if ok else "X", " → ".join(talk))
            if show_all or not ok:
                print("\n".join(f"    {line}" for line in log))
    print("\n유형별 결과")
    for kind, marks in scores.items():
        print(f"  {sum(marks)}/{len(marks)}  {kind}")
    marks = [mark for row in scores.values() for mark in row]
    print(f"  맞음 {sum(marks)}/{len(marks)}")


def run(
    engine: Engine,
    ai: AiServices,
    talk: list[str],
    is_right: Check,
    *,
    species: str = "dog",
    confirms: bool = False,
) -> tuple[bool, list[str]]:
    """confirms이면 마지막에 "지울까요?"라고 물었을 때 "응"이라고 답하고 채점한다."""
    listening = _Listening(ai.record_extractor)
    ai = replace(ai, record_extractor=listening)
    saved = Saved(today=today_kst())
    with engine.connect() as connection, connection.begin() as outer:
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            try:
                _talk(session, ai, listening, talk, saved, species, confirms)
                ok = is_right(saved)
            except (ApiError, AiError) as error:
                saved.log.append(f"실패: {getattr(error, 'code', None) or type(error).__name__}")
                ok = False
        outer.rollback()
    return ok, saved.log


def _talk(
    session: Session,
    ai: AiServices,
    listening: _Listening,
    talk: list[str],
    saved: Saved,
    species: str,
    confirms: bool,
) -> None:
    user = User()
    session.add(user)
    session.flush()
    pet = Pet(
        user_id=user.id,
        name="트러플",
        species=species,
        age_value=3,
        age_unit="year",
        age_reference_date=saved.today,
    )
    session.add(pet)
    session.flush()
    conversation = Conversation(user_id=user.id, pet_id=pet.id, title="점검")
    session.add(conversation)
    session.flush()
    turns = list(talk)
    while turns:
        text = turns.pop(0)
        listening.heard = "(AI를 부르지 않음)"
        body = MessageCreate(content=text, input_source="text")
        reply = service.send_message(session, user, conversation.id, body, ai).assistant_message
        words = [reply.opening, *(f"{c.title} {c.body or ''}".strip() for c in reply.cards)]
        saved.replies.append(" / ".join(word for word in words if word) or (reply.content or ""))
        saved.log += [f"보호자: {text}", f"  이해: {listening.heard}", f"  답: {saved.replies[-1]}"]

        pending = conversation.pending_payload or {}
        if confirms and not turns and pending.get("type") == "remove":
            turns, confirms = ["응"], False

    saved.schedules = list(session.scalars(select(Schedule).where(Schedule.pet_id == pet.id)))
    saved.activities = list(
        session.scalars(select(Activity).where(Activity.pet_id == pet.id).order_by(Activity.id))
    )
    saved.notes = list(session.scalars(select(HealthNote).where(HealthNote.pet_id == pet.id)))
    saved.weights = list(
        session.scalars(select(WeightMeasurement).where(WeightMeasurement.pet_id == pet.id))
    )
    rows = session.execute(
        select(Schedule.schedule_type, ScheduleOccurrence.occurs_on, ScheduleOccurrence.start_time)
        .join(ScheduleOccurrence, ScheduleOccurrence.schedule_id == Schedule.id)
        .where(Schedule.pet_id == pet.id, ScheduleOccurrence.status == "planned")
    )
    saved.plans = [(kind, day, at.strftime("%H:%M") if at else None) for kind, day, at in rows]
    for row in saved.activities:
        detail = " · ".join((row.description or "").splitlines())
        saved.log.append(f"저장: {row.activity_type} {row.occurred_on} {row.title} {detail}")
    saved.log += [f"저장: {note.note_type} {note.noted_on} {note.content}" for note in saved.notes]
    saved.log += [f"저장: 몸무게 {w.weight_kg} {w.measured_on}" for w in saved.weights]
    saved.log += [f"저장: 일정 {kind} {day} {at or ''}" for kind, day, at in saved.plans]


if __name__ == "__main__":
    main()
