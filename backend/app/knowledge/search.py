"""검수한 지식 자료 찾기 (DB 설계서 RAG 규칙, NFR-021).

검수(reviewed)된 자료 중 같은 분류, 같은 종(또는 both)만 찾는다.
대상 이름이나 다른 이름이 질문과 같으면 먼저 쓰고, 아니면 벡터 거리가 가까운 것만 쓴다.
질병은 이름이 같을 때만 쓴다. 이름이 비슷해도 다른 병일 수 있다 (갑상선 기능 저하증과 항진증).
이름은 띄어쓰기를 빼고 비교한다.
이름이 등록된 대상인데 그 종의 검수된 자료가 없으면, 비슷한 다른 대상의 자료로 대신 답하지 않는다.
"""

from sqlalchemy import ColumnElement, Text, exists, func, select
from sqlalchemy.orm import Session

from app.ai.interfaces import Embedder
from app.ai.schemas import KnowledgeHit, KnowledgeQuery
from app.knowledge.models import KnowledgeChunk, KnowledgeDocument

_CANDIDATES = 20


def search(
    session: Session,
    embedder: Embedder,
    query: KnowledgeQuery,
    *,
    max_distance: float,
    limit: int = 3,
    section: int = 0,
) -> list[KnowledgeHit]:
    """근거가 없으면 빈 목록을 준다. 임베딩이 실패하면 AiError를 그대로 낸다.

    질문별로 나눈 자료는 section 칸을, 그 칸이 없으면 첫 칸을 준다.
    """
    text = f"{query.subject} {query.context}" if query.context else query.subject
    vector = embedder.embed([text])[0]
    named = _named(query.subject)
    distance = KnowledgeChunk.embedding.cosine_distance(vector).label("distance")
    rows = session.execute(
        select(KnowledgeDocument, KnowledgeChunk.content, distance, named.label("named"))
        .join(KnowledgeChunk, KnowledgeChunk.document_id == KnowledgeDocument.id)
        .where(
            KnowledgeDocument.review_status == "reviewed",
            KnowledgeDocument.category == query.category,
            KnowledgeDocument.species.in_([query.species, "both"]),
        )
        .order_by(named.desc(), distance)
        .limit(_CANDIDATES)
    ).all()
    if not any(row.named for row in rows) and _is_registered(session, query.category, named):
        return []

    hits: list[KnowledgeHit] = []
    seen = set()
    for document, content, gap, is_named in rows:
        if document.id in seen or (
            not is_named and (query.category == "disease" or gap > max_distance)
        ):
            continue
        seen.add(document.id)
        parts = _sections(session, document)
        index = section if section < len(parts) else 0
        if len(parts) > 1:
            content = parts[index]
        hits.append(
            KnowledgeHit(
                document_id=document.id,
                title=document.title,
                content=content,
                source_org=document.source_org,
                source_url=document.source_url,
                source_updated_on=document.source_updated_on,
                score=max(0.0, 1.0 - gap),
                section_count=len(parts),
                section=index,
            )
        )
        if len(hits) == limit:
            break
    return hits


def _named(subject: str) -> ColumnElement[bool]:
    """대상 이름이나 다른 이름이 같은지 띄어쓰기를 빼고 본다."""
    name = "".join(subject.split())
    names = func.array_to_string(KnowledgeDocument.aliases, "|", type_=Text)
    joined = "|" + func.replace(KnowledgeDocument.subject + "|" + names, " ", "", type_=Text) + "|"
    return joined.contains(f"|{name}|", autoescape=True)


def _sections(session: Session, document: KnowledgeDocument) -> list[str]:
    return list(
        session.scalars(
            select(KnowledgeChunk.content)
            .where(KnowledgeChunk.document_id == document.id)
            .order_by(KnowledgeChunk.chunk_index)
        )
    )


def has_subject(session: Session, category: str, species: str, subject: str) -> bool:
    """검수된 자료에 그 이름이 있는지 본다."""
    named = _named(subject)
    return bool(
        session.scalar(
            select(
                exists().where(
                    KnowledgeDocument.category == category,
                    KnowledgeDocument.species.in_([species, "both"]),
                    KnowledgeDocument.review_status == "reviewed",
                    named,
                )
            )
        )
    )


def _is_registered(session: Session, category: str, named: ColumnElement[bool]) -> bool:
    return bool(
        session.scalar(select(exists().where(KnowledgeDocument.category == category, named)))
    )
