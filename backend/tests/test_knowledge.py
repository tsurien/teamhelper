"""챗봇의 음식·질병 안내와 섭취 경고 (RAG) 테스트."""

import json
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.activities.models import Activity
from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.fakes import FakeEmbedder, fake_ai_services
from app.ai.food_safety import FoodSafeRecords
from app.ai.provider import get_ai_services
from app.ai.schemas import KnowledgeQuery, RecordContext, RecordExtraction
from app.chat.models import Message
from app.health.models import HealthNote
from app.knowledge import seed as seed_module
from app.knowledge.models import KnowledgeChunk, KnowledgeDocument
from app.knowledge.search import search
from app.knowledge.seed import seed
from app.knowledge.topics import SECTIONS
from app.main import app
from app.pets.models import Pet
from tests.conftest import Member

_embedder = FakeEmbedder()


@pytest.fixture(autouse=True)
def _clean_knowledge(db: Session) -> Iterator[None]:
    yield
    db.rollback()
    db.execute(delete(KnowledgeDocument))
    db.commit()


def _add(
    db: Session,
    subject: str,
    *,
    category: str = "food",
    species: str = "dog",
    reviewed: bool = True,
    aliases: Sequence[str] = (),
    vector_text: str | None = None,
) -> KnowledgeDocument:
    document = KnowledgeDocument(
        doc_key=f"{category}-{subject}-{species}-{reviewed}",
        category=category,
        species=species,
        subject=subject,
        aliases=list(aliases),
        title=f"[시험] {subject} 자료",
        source_org="시험 기관",
        source_url="https://example.com/test",
        license_note="시험용",
        source_updated_on=date(2026, 1, 1),
        review_status="reviewed" if reviewed else "pending",
        reviewed_by="시험" if reviewed else None,
        reviewed_on=date(2026, 1, 2) if reviewed else None,
    )
    db.add(document)
    db.flush()
    content = f"{subject} 시험용 문구입니다."
    db.add(
        KnowledgeChunk(
            document_id=document.id,
            chunk_index=0,
            content=content,
            embedding=_embedder.embed([vector_text or content])[0],
            embedding_model="fake",
        )
    )
    db.commit()
    return document


def _cards(reply: dict) -> list[dict]:
    return reply["assistant_message"]["cards"]


def _count(db: Session, model: type, member: Member) -> int:
    db.expire_all()
    return len(db.scalars(select(model).where(model.pet_id == member.pet_id)).all())


def test_question_gets_an_answer_with_sources_and_saves_no_record(member: Member, db: Session):
    _add(db, "포도")
    reply = member.say(member.talk(), "강아지가 포도 먹어도 돼?")
    [card] = _cards(reply)
    assert card["kind"] == "answer" and "포도 시험용 문구" in card["body"]
    assert {"label": "기준일", "value": "2026-01-01", "badge": None} in card["details"]
    assert reply["assistant_message"]["sources"] == [
        {
            "title": "[시험] 포도 자료",
            "source_org": "시험 기관",
            "source_url": "https://example.com/test",
            "source_updated_on": "2026-01-01",
        }
    ]
    assert _count(db, HealthNote, member) == _count(db, Activity, member) == 0


def test_sources_are_kept_in_message_history(member: Member, db: Session):
    _add(db, "양파")
    talk = member.talk()
    member.say(talk, "양파 먹어도 돼?")
    answer = member.get(f"/conversations/{talk}/messages").json()["items"][0]
    assert answer["role"] == "assistant" and answer["sources"][0]["title"] == "[시험] 양파 자료"


def test_unreviewed_and_other_species_documents_are_not_used(member: Member, db: Session):
    _add(db, "포도", reviewed=False)
    _add(db, "포도", species="cat")
    reply = member.say(member.talk(), "포도 먹어도 돼?")
    [card] = _cards(reply)
    assert card["kind"] == "answer" and "확인된 자료가 없어요" in card["title"]
    assert reply["assistant_message"]["sources"] == []


def test_alias_and_close_vectors_are_found_but_far_ones_are_not(member: Member, db: Session):
    _add(db, "건포도", aliases=["포도"])
    _add(db, "청포도 주스", vector_text="포도")
    _add(db, "산책 간식", vector_text="산책길 간식 고르기")
    reply = member.say(member.talk(), "포도 먹어도 돼?")
    titles = [source["title"] for source in reply["assistant_message"]["sources"]]
    assert titles == ["[시험] 건포도 자료", "[시험] 청포도 주스 자료"]


@pytest.mark.parametrize("other", [{"reviewed": False}, {"species": "cat"}])
def test_known_food_without_usable_document_is_not_answered_with_a_similar_one(
    member: Member, db: Session, other: dict
):
    _add(db, "포도", **other)
    _add(db, "청포도 주스", vector_text="포도")
    reply = member.say(member.talk(), "포도 먹어도 돼?")
    assert "확인된 자료가 없어요" in _cards(reply)[0]["title"]


def test_eating_warns_every_time_and_keeps_the_record(member: Member, db: Session):
    _add(db, "초콜릿")
    talk = member.talk()
    first = member.say(talk, "초코가 초콜릿을 먹었어")
    saved, card = _cards(first)  # 먹었다는 말은 건강 메모로 저장하고 경고한다.
    assert saved["kind"] == "saved" and card["kind"] == "warning"
    assert "동물병원" in card["title"]
    assert first["assistant_message"]["sources"][0]["title"] == "[시험] 초콜릿 자료"
    assert _count(db, HealthNote, member) == 1

    again = member.say(talk, "초콜릿 먹었어")
    assert [card["kind"] for card in _cards(again)] == ["saved", "warning"]
    assert again["assistant_message"]["sources"] == first["assistant_message"]["sources"]


@pytest.mark.parametrize("broken", [False, True])
def test_rules_catch_dangerous_foods_the_ai_missed(member: Member, db: Session, broken: bool):
    class Missed:
        def extract(self, text: str, context: RecordContext) -> RecordExtraction:
            if broken:
                raise AiUnavailableError
            return RecordExtraction()

    app.dependency_overrides[get_ai_services] = lambda: replace(
        fake_ai_services(), record_extractor=FoodSafeRecords(Missed())
    )
    try:
        reply = member.say(member.talk(), "초코가 포도와 양파를 먹었어")
    finally:
        del app.dependency_overrides[get_ai_services]
    warnings = [card["title"] for card in _cards(reply) if card["kind"] == "warning"]
    assert len(warnings) == 2 and _count(db, HealthNote, member) == 2


def test_search_failure_still_warns_and_saves_records(member: Member, db: Session):
    class Broken:
        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            raise AiUnavailableError

    app.dependency_overrides[get_ai_services] = lambda: replace(
        fake_ai_services(), embedder=Broken()
    )
    try:
        warned = member.say(member.talk(), "산책했는데 포도 먹었어")
        asked = member.say(member.talk(), "포도 먹어도 돼?")
    finally:
        del app.dependency_overrides[get_ai_services]

    assert {card["kind"] for card in _cards(warned)} >= {"saved", "warning"}
    assert _count(db, Activity, member) == 1
    assert [card["kind"] for card in _cards(asked)] == ["notice"]


def test_seed_data_answers_the_scenario_questions(member: Member, db: Session):
    count = seed(db, _embedder, "fake")
    assert seed(db, _embedder, "fake") == count
    db.commit()
    assert db.scalar(select(func.count()).select_from(KnowledgeDocument)) == count
    assert db.scalar(select(func.count()).select_from(KnowledgeChunk)) > count
    talk = member.talk()
    for question, words in {
        "포도 먹어도 돼?": "포도는 강아지에게 주면 안 돼요",
        "사과 먹어도 돼?": "사과는 강아지가 먹어도 되는 과일이에요",
        "강아지가 감 먹어도 돼?": "감은 강아지에게 잘 익은 과육만",
        "배는 조금 줘도 돼?": "배는 강아지에게 과육만",
        "단감 먹어도 돼?": "감은 강아지에게 잘 익은 과육만",
        "레몬 먹어도 돼?": "레몬과 라임은 강아지와 고양이 모두에게 주지 않는",
        "기관지염이 뭐야?": "기관지염은 숨이 지나는",
        "슬개골 탈구가 뭐야?": "슬개골 탈구는 무릎뼈가",
    }.items():
        [card] = _cards(member.say(talk, question))
        assert card["body"].startswith(words)
    # 근거가 부족한 자료는 넣어 두기만 하고 답에는 쓰지 않는다.
    for question in ("유자 먹어도 돼?", "두부 먹어도 돼?"):
        [card] = _cards(member.say(talk, question))
        assert "확인된 자료가 없어요" in card["title"]


def test_seed_names_are_unique_per_species(db: Session):
    seed(db, _embedder, "fake")
    names = [
        (document.category, species, name)
        for document in db.scalars(select(KnowledgeDocument))
        for species in (("dog", "cat") if document.species == "both" else (document.species,))
        for name in (document.subject, *document.aliases)
    ]
    assert len(names) == len(set(names))
    db.rollback()


def test_sections_answer_only_what_was_asked(member: Member, db: Session):
    seed(db, _embedder, "fake")
    db.commit()
    talk = member.talk()
    for question, words in {
        "당뇨병이 뭐야?": "당뇨는 인슐린이 부족하거나",
        "당뇨 증상이 뭐야?": "물을 많이 마시고",
        "슬개골 탈구 언제 병원에 가?": "다리를 드는 일이",
        "포도 왜 위험해?": "신장이 갑자기",
    }.items():
        reply = member.say(talk, question)
        [card] = _cards(reply)
        assert card["kind"] == "answer" and card["body"].startswith(words)
        assert len(reply["assistant_message"]["sources"]) == 1
        assert all(action["id"].startswith("ask:") for action in card["actions"])
        assert question not in [action["id"].removeprefix("ask:") for action in card["actions"]]


def test_buttons_answer_without_ai_and_save_nothing(member: Member, db: Session):
    class NoAi:
        def extract(self, text: str, context: RecordContext) -> RecordExtraction:
            raise AssertionError("AI를 부르면 안 된다")

    seed(db, _embedder, "fake")
    db.commit()
    app.dependency_overrides[get_ai_services] = lambda: replace(
        fake_ai_services(), record_extractor=NoAi()
    )
    try:
        talk = member.talk()
        for start in ("당뇨 어떤 병이야?", "슬개골 탈구 어떤 병이야?", "포도 먹어도 돼?"):
            [card] = _cards(member.say(talk, start))
            bodies = {card["body"]}
            for action in card["actions"]:
                [card] = _cards(member.say(talk, action["id"].removeprefix("ask:")))
                assert card["kind"] == "answer"
                bodies.add(card["body"])
            assert len(bodies) == len(card["actions"]) + 1
    finally:
        del app.dependency_overrides[get_ai_services]
    assert _count(db, HealthNote, member) == _count(db, Activity, member) == 0


@pytest.mark.parametrize("species", ["dog", "cat"])
def test_every_section_is_short_and_reachable(member: Member, db: Session, species: str):
    db.get_one(Pet, uuid.UUID(member.pet_id)).species = species
    seed(db, _embedder, "fake")
    db.commit()
    rows = json.loads(Path(seed_module.__file__).with_name("seed_data.json").read_text("utf-8"))
    talk = member.talk()
    for row in (row for row in rows if "sections" in row and row["species"] in (species, "both")):
        for section in SECTIONS[row["category"]]:
            text = row["sections"][section.key]
            assert 0 < len(text) <= 300, (row["doc_key"], section.key)
            reply = member.say(talk, section.ask.format(s=row["subject"]))
            assert [card["body"] for card in _cards(reply)] == [text]
            db.execute(delete(Message))  # 1분에 보낼 수 있는 수를 넘지 않게 비운다.
            db.commit()


def test_similar_disease_names_do_not_borrow_another_card(member: Member, db: Session):
    db.get_one(Pet, uuid.UUID(member.pet_id)).species = "cat"
    seed(db, _embedder, "fake")
    db.commit()
    talk = member.talk()
    for text in ("급성 신부전 증상이 뭐야?", "갑상선 기능 저하증이 뭐야?"):
        reply = member.say(talk, text)
        assert "확인된 자료가 없어요" in _cards(reply)[0]["title"], text
        assert reply["assistant_message"]["sources"] == []


def test_disease_needs_its_own_name_even_when_vectors_are_close(db: Session):
    _add(db, "갑상선 기능 항진증", category="disease", species="cat")
    db.commit()

    def find(subject: str) -> int:
        query = KnowledgeQuery(category="disease", species="cat", subject=subject)
        return len(search(db, _embedder, query, max_distance=2.0))

    assert find("갑상선기능 항진증") == 1  # 띄어쓰기만 다르면 같은 이름이다.
    assert find("갑상선 기능 저하증") == 0


def test_seed_does_not_call_ai_again_when_nothing_changed(
    db: Session, monkeypatch: pytest.MonkeyPatch
):
    """OpenAI가 멈춰도 이미 넣은 자료로 서버가 켜져야 한다 (2026-12-30)."""

    class Down:
        def embed(self, texts: list[str]) -> list[list[float]]:
            raise AiTimeoutError

    monkeypatch.setattr("app.knowledge.seed._RETRY_WAITS", (0, 0))
    count = seed(db, _embedder, "fake")
    assert seed(db, Down(), "fake") == count
    with pytest.raises(AiTimeoutError):
        seed(db, Down(), "other-model")


def test_seed_tries_again_when_ai_is_slow(db: Session, monkeypatch: pytest.MonkeyPatch):
    class Slow:
        calls = 0

        def embed(self, texts: list[str]) -> list[list[float]]:
            self.calls += 1
            if self.calls == 1:
                raise AiTimeoutError
            return _embedder.embed(texts)

    monkeypatch.setattr("app.knowledge.seed._RETRY_WAITS", (0, 0))
    assert seed(db, Slow(), "slow-model") > 0
