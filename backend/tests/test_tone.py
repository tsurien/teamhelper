"""받아주는 말과 인사 테스트. AI 없이 정해진 문장만 쓴다."""

import pytest
from sqlalchemy.orm import Session

from app.ai.fakes import FakeEmbedder
from app.chat import tone
from app.knowledge.seed import seed
from tests.conftest import Member


def _say(member: Member, text: str) -> tuple[str | None, list[dict]]:
    message = member.say(member.talk(), text)["assistant_message"]
    return message["opening"], message["cards"]


def test_walk_is_received_with_the_time_that_was_said(member: Member):
    opening, cards = _say(member, "오늘 저녁에 40분 산책했어")
    assert opening is not None and "40분이나 산책하고 오셨군요!" in opening
    assert [card["kind"] for card in cards] == ["saved", "follow_up"]
    assert "사진" not in opening  # 질문이 있으면 제안까지 하지 않는다.
    opening, _ = _say(member, "공원에서 30분 산책했어")
    assert opening is not None and "사진이 있으면" in opening


def test_symptom_gets_concern_without_judgement(member: Member):
    opening, cards = _say(member, "공원에서 30분 산책했는데 기침을 했어")
    assert opening is not None and "동물병원에 연락" in opening and "오셨군요" not in opening
    assert "saved" in [card["kind"] for card in cards]


@pytest.mark.parametrize("text", ["안녕", "안녕하세요!", "크럼비야 안녕~", "고마워", "좋은 아침"])
def test_greeting_is_answered_without_records(member: Member, text: str):
    opening, cards = _say(member, text)
    assert opening is None and [card["kind"] for card in cards] == ["notice"]
    assert "들려주" in (cards[0]["body"] or "")


@pytest.mark.parametrize("text", ["죽고 싶어", "요즘 살고 싶지 않아", "산책했어. 죽고 싶다"])
def test_person_in_danger_gets_help_first(member: Member, text: str):
    _, cards = _say(member, text)
    assert "109" in cards[0]["body"] and len(cards) == 1


def test_warning_and_answers_keep_their_fixed_words(member: Member, db: Session):
    seed(db, FakeEmbedder(), "fake")
    db.commit()
    for text in ("산책했는데 포도 먹었어", "당뇨 증상이 뭐야?"):
        assert _say(member, text)[0] is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("산책하다가 발을 다쳤어", "신경 쓰이셨겠어요"),
        ("아파트 앞에서 산책했어", "산책하고 오셨군요"),
        ("사료가 떨어졌는데 산책했어", "산책하고 오셨군요"),
        ("초코가 무지개다리를 건넜어. 마지막 산책이었어", "마음이 많이 아프시겠어요"),
        ("죽고 싶다. 산책은 했어", "109"),
        ("20분 늦게 산책했어", "산책하고 오셨군요"),
    ],
)
def test_opening_follows_the_story(text: str, expected: str):
    line = tone.opening(["walk"], text, "초코", has_question=True)
    assert line is not None and expected in line


def test_nothing_saved_means_no_opening():
    assert tone.opening([], "산책했어", "초코", has_question=False) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("오늘 좀 힘들었어", "마음이 그러셨군요"),
        ("너무 귀여워", "기분 좋아지는 이야기"),
        ("초코가 하늘나라로 갔어", "마음이 많이 아프시겠어요"),
        ("절뚝거려", "신경 쓰이셨겠어요"),
        ("ㅋㅋㅋ", "들려주시면"),
    ],
)
def test_small_talk_is_received_in_one_sentence(text: str, expected: str):
    assert expected in tone.small_talk(text, "초코").title


def test_farewell_is_not_followed_by_questions(member: Member):
    opening, cards = _say(member, "무지개다리를 건넜어. 어제 산책했어")
    assert opening is not None and "마음이 많이 아프시겠어요" in opening
    assert [card["kind"] for card in cards] == ["saved"]
