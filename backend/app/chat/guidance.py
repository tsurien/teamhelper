"""음식·질병 질문 답변과 섭취 경고 (API-025 처리 규칙, FR-073~075, NFR-021, NFR-024).

- 검수한 자료로만 답하고 출처를 함께 준다. 질문과 답변은 건강 기록으로 저장하지 않는다.
- 먹었거나 먹은 것으로 의심되면 검색이 실패해도 동물병원 연락을 권한다. 먹었다고 할 때마다 전체를 안내한다.
- 진단·처방·용량은 말하지 않는다. 검색이 실패해도 다른 기록 저장은 막지 않는다.
"""

import re
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.ai.errors import AiError
from app.ai.interfaces import Embedder
from app.ai.schemas import KnowledgeHit, KnowledgeQuery, KnowledgeQuestion
from app.chat import cards
from app.chat.schemas import Card, Source
from app.core.config import get_settings
from app.knowledge import search, topics
from app.pets.models import Pet

_EXCERPT = 300
_QUALIFIERS = "급성|류마티스|면역매개성|감염성|세균성|확장성|고관절"


@dataclass
class Guidance:
    cards: list[Card] = field(default_factory=list)
    sources: list[Source] = field(default_factory=list)


def guide(
    session: Session, embedder: Embedder, *, pet: Pet, question: KnowledgeQuestion, text: str
) -> Guidance:
    question = _keep_qualifier(question, text)
    section = topics.pick_section(question.category, text)
    hits, failed = _search(session, embedder, pet, question, section)
    sources = [_source(hit) for hit in hits]
    top = hits[0] if hits else None
    if question.ate:
        return Guidance([cards.food_warning(question.subject, top)], sources)
    if failed:
        return Guidance([cards.notice("지금은 정보를 찾을 수 없어요. 잠시 뒤 다시 물어봐 주세요.")])
    if top is None:
        return Guidance([cards.no_evidence(question.subject)])
    if top.section_count > 1:  # 질문별로 나눈 자료는 그 자료 하나로만 답한다.
        card = cards.topic_answer(question.category, question.subject, top)
        return Guidance([card], [_source(top)])
    return Guidance([cards.answer(question.subject, _excerpt(top.content), top)], sources)


def _keep_qualifier(question: KnowledgeQuestion, text: str) -> KnowledgeQuestion:
    """AI가 '급성 신부전'을 '신부전'으로 줄여도 만성 자료로 답하지 않게, 앞말을 되살린다."""
    if question.category != "disease":
        return question
    found = re.search(rf"({_QUALIFIERS})\s*{re.escape(question.subject)}", text)
    if found is None:
        return question
    return question.model_copy(update={"subject": f"{found[1]} {question.subject}"})


def from_button(session: Session, pet: Pet, text: str) -> KnowledgeQuestion | None:
    """이어 묻기 버튼의 말이면 AI 없이 질문으로 바꾼다. 자료에 없는 이름이면 AI에 맡긴다."""
    found = topics.button_subject(text.strip())
    if found and search.has_subject(session, found[0], pet.species, found[1]):
        return KnowledgeQuestion(category=found[0], subject=found[1])
    return None


def _search(
    session: Session, embedder: Embedder, pet: Pet, question: KnowledgeQuestion, section: int
) -> tuple[list[KnowledgeHit], bool]:
    query = KnowledgeQuery(
        category=question.category, species=pet.species, subject=question.subject
    )
    try:
        hits = search.search(
            session,
            embedder,
            query,
            max_distance=get_settings().knowledge_max_distance,
            section=section,
        )
    except AiError:
        return [], True
    return hits, False


def _source(hit: KnowledgeHit) -> Source:
    return Source(
        title=hit.title,
        source_org=hit.source_org,
        source_url=hit.source_url,
        source_updated_on=hit.source_updated_on,
    )


def _excerpt(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _EXCERPT else text[: _EXCERPT - 1] + "…"
