"""여러 번 주고받는 대화를 실제 OpenAI로 해 보고, 저장된 결과가 맞는지 보여 준다.

docker compose exec backend python -m app.ai.dialogue_check

실제 서비스 코드를 그대로 쓴다. 임시 보호자와 반려동물로 하고, 끝나면 모두 되돌려 아무것도 남기지 않는다.
"""

import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.interfaces import AiServices
from app.ai.provider import get_ai_services
from app.auth.models import User
from app.chat import service
from app.chat.models import Conversation
from app.chat.schemas import MessageCreate
from app.core.clock import today_kst
from app.core.config import get_settings
from app.core.db import get_engine
from app.core.errors import ApiError
from app.pets.models import Pet
from app.schedules.models import Schedule


@dataclass
class Saved:
    walks: list[Activity]
    vets: list[Schedule]
    today: date

    def walk(self, *words: str) -> bool:
        """산책이 하나뿐이고 설명이나 처음 한 말에 이 낱말이 다 있다."""
        if len(self.walks) != 1:
            return False
        said = f"{self.walks[0].description or ''} {self.walks[0].raw_text or ''}"
        return all(word in said for word in words)

    def vet(self, days: int, at: str | None) -> bool:
        if len(self.vets) != 1:
            return False
        found = self.vets[0].start_time
        is_day = self.vets[0].starts_on == self.today + timedelta(days=days)
        return is_day and (found.strftime("%H:%M") if found else None) == at


CASES: list[tuple[str, list[str], Callable[[Saved], bool]]] = [
    (
        "빈칸을 하나씩 채우기",
        ["산책했어", "한 40분?", "보라매공원"],
        lambda s: s.walk("40분", "보라매공원"),
    ),
    (
        "고쳐 말하기",
        ["오늘 40분 산책했어", "아 40분 아니고 30분"],
        lambda s: s.walk("30분") and "40분" not in (s.walks[0].description or ""),
    ),
    (
        "날짜 고치기",
        ["공원에서 30분 산책했어", "아 그거 어제 일이야"],
        lambda s: s.walk() and s.walks[0].occurred_on == s.today - timedelta(days=1),
    ),
    (
        "다른 이야기를 했다가 돌아오기",
        ["산책했어", "내일 병원 예약했어", "오후 3시야", "아 아까 공원은 보라매공원"],
        lambda s: s.walk("보라매공원") and s.vet(1, "15:00"),
    ),
    (
        "모른다고 하기",
        ["산책했어", "잘 모르겠는데", "오늘 날씨 좋더라"],
        lambda s: s.walk() and not s.walks[0].description,
    ),
    (
        "날짜 묻는 중에 다른 이야기",
        ["병원 예약해야 하는데", "근데 오늘 공원에서 40분 걸었어", "병원은 내일로 할게"],
        lambda s: s.walk("40분") and s.vet(1, None),
    ),
    (
        "새 산책은 새로 저장",
        ["아침에 공원에서 30분 산책했어", "저녁에도 또 산책했어"],
        lambda s: len(s.walks) == 2,
    ),
    (
        "잡담은 저장하지 않기",
        ["오늘 회사에서 너무 힘들었어", "응 그래도 트러플 보니까 풀린다", "ㅋㅋㅋ 고마워"],
        lambda s: not s.walks and not s.vets,
    ),
]


def main() -> None:
    if get_settings().openai_api_key is None:
        sys.exit("OPENAI_API_KEY가 없습니다.")
    results = [
        _run(get_engine(), get_ai_services(), name, talk, is_right)
        for name, talk, is_right in CASES
    ]
    print(f"\n맞음 {sum(results)}/{len(results)}")


def _run(
    engine: Engine,
    ai: AiServices,
    name: str,
    talk: list[str],
    is_right: Callable[[Saved], bool],
) -> bool:
    print(f"\n■ {name}")
    with engine.connect() as connection, connection.begin() as outer:
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            try:
                ok = _talk(session, ai, talk, is_right)
            except ApiError as error:
                print(f"  실패: {error.code}")
                ok = False
        outer.rollback()
    print("  → 맞음" if ok else "  → 틀림")
    return ok


def _talk(
    session: Session, ai: AiServices, talk: list[str], is_right: Callable[[Saved], bool]
) -> bool:
    user = User()
    session.add(user)
    session.flush()
    pet = Pet(
        user_id=user.id,
        name="트러플",
        species="dog",
        age_value=3,
        age_unit="year",
        age_reference_date=today_kst(),
    )
    session.add(pet)
    session.flush()
    conversation = Conversation(user_id=user.id, pet_id=pet.id, title="점검")
    session.add(conversation)
    session.flush()
    for text in talk:
        started = time.monotonic()
        body = MessageCreate(content=text, input_source="text")
        reply = service.send_message(session, user, conversation.id, body, ai).assistant_message
        said = [reply.opening or "", *(card.title for card in reply.cards)]
        print(f"  보호자: {text}")
        print(f"  크럼비: {' / '.join(filter(None, said))} ({time.monotonic() - started:.1f}초)")
    saved = Saved(
        walks=_rows(session, Activity, pet.id, Activity.activity_type == "walk"),
        vets=_rows(session, Schedule, pet.id, Schedule.schedule_type == "vet"),
        today=today_kst(),
    )
    for row in saved.walks:
        print(f"  저장: 산책 {row.occurred_on} {' · '.join((row.description or '').splitlines())}")
    for plan in saved.vets:
        print(f"  저장: {plan.title} {plan.starts_on} {plan.start_time or '시각 없음'}")
    return is_right(saved)


def _rows[T](session: Session, model: type[T], pet_id: uuid.UUID, kind: object) -> list[T]:
    return list(session.scalars(select(model).where(model.pet_id == pet_id, kind)))


if __name__ == "__main__":
    main()
