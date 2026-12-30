"""AI가 받아주는 말: 밝은 이야기에만 쓰고, 지어낸 말은 버린다."""

from collections.abc import Callable, Sequence
from dataclasses import replace

import pytest
from sqlalchemy.orm import Session

from app.ai.errors import AiTimeoutError
from app.ai.fakes import FakeEmbedder, fake_ai_services
from app.ai.provider import get_ai_services
from app.chat import warmth
from app.knowledge.seed import seed
from app.main import app
from tests.conftest import Member


class _Writer:
    def __init__(self, line: str | Exception | None) -> None:
        self._line = line
        self.calls: list[tuple[str, list[str]]] = []

    def write(
        self, text: str, turns: Sequence[str], pet_name: str, *, saved: Sequence[str]
    ) -> str | None:
        self.calls.append((text, list(turns)))
        if isinstance(self._line, Exception):
            raise self._line
        return self._line


@pytest.fixture
def use():
    def start(line: str | Exception | None) -> _Writer:
        writer = _Writer(line)
        services = replace(fake_ai_services(), reply_writer=writer)
        app.dependency_overrides[get_ai_services] = lambda: services
        return writer

    yield start
    app.dependency_overrides.pop(get_ai_services, None)


def _opening(member: Member, talk: str, text: str) -> str | None:
    return member.say(talk, text)["assistant_message"]["opening"]


def test_everyday_story_is_received_by_ai(member: Member, use: Callable[..., _Writer]):
    writer = use("저녁에 40분이나 함께 걸으셨네요!")
    talk = member.talk()
    assert _opening(member, talk, "오늘 저녁에 40분 산책했어") == "저녁에 40분이나 함께 걸으셨네요!"
    member.say(talk, "또 산책했어")
    text, turns = writer.calls[1]
    assert text == "또 산책했어"
    assert [turn[:4] for turn in turns] == ["보호자:", "크럼비:"]


@pytest.mark.parametrize("line", [AiTimeoutError(), None, "한강에서 50분이나 걸으셨네요!"])
def test_fixed_words_are_used_when_ai_cannot(
    line: str | Exception | None, member: Member, use: Callable[..., _Writer]
):
    use(line)
    reply = member.say(member.talk(), "40분 산책했어")["assistant_message"]
    assert "40분이나 산책하고 오셨군요!" in reply["opening"]
    assert reply["cards"][0]["kind"] == "saved"


def test_sick_or_guided_stories_never_reach_ai(
    member: Member, db: Session, use: Callable[..., _Writer]
):
    seed(db, FakeEmbedder(), "fake")
    db.commit()
    writer = use("신나는 하루였네요!")
    talk = member.talk()
    for text in ("산책하다 기침했어", "포도 먹었어", "당뇨가 뭐야?", "안녕", "산책했어"):
        member.say(talk, text)
    assert writer.calls == []  # 마지막 산책도 아픈 이야기 바로 뒤라서 정해진 말로 받는다.


@pytest.mark.parametrize(
    "line",
    [
        "저녁에 40분이나 함께 걸으셨네요!",
        "피곤하셨을 텐데 산책까지 다녀오셨네요.",
        "초코랑 보낸 저녁이 참 다정하네요.",
    ],
)
def test_kind_lines_pass(line: str):
    assert warmth.is_safe(line, ["피곤했지만 저녁에 40분 산책했어"])


@pytest.mark.parametrize(
    "line",
    [
        "50분이나 걸으셨네요!",
        "한강공원까지 다녀오셨네요!",
        "햇살 좋은 날이었겠네요!",
        "이 정도면 건강해질 거예요!",
        "산책 기록을 저장했어요!",
        "어디로 다녀오셨어요?",
        "정말 잘했다!",
        "네요",
        "",
    ],
)
def test_made_up_or_unsafe_lines_are_dropped(line: str):
    assert not warmth.is_safe(line, ["저녁에 40분 산책했어"])
