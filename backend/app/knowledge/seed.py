"""음식·질병 자료를 DB에 넣는다: python -m app.knowledge.seed

자료는 seed_data.json에 있고, 원문을 옮기지 않고 한국어로 짧게 요약했다.
근거가 부족한 자료는 "status": "pending"으로 두며, 챗봇은 이 자료로 답하지 않는다.
여러 번 실행해도 같다. AI 키를 넣거나 빼면 임베딩이 달라지므로 다시 실행해야 한다.
"""

import json
import time
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (모든 테이블을 등록한다)
from app.ai.errors import AiError
from app.ai.interfaces import Embedder
from app.ai.openai_embedder import OpenAiEmbedder
from app.ai.provider import get_ai_services
from app.core.config import get_settings
from app.core.db import get_engine
from app.knowledge.models import KnowledgeChunk, KnowledgeDocument
from app.knowledge.topics import SECTIONS

_DATA = Path(__file__).with_name("seed_data.json")
_LICENSE = "원문을 옮기지 않고 사실만 요약함"
# 수의사가 확인한 자료가 아니다. 서비스를 공개하기 전에 전문가 검수가 필요하다.
_REVIEWER = "시연용 원문 대조 (수의사 검수 전)"
_REVIEWED_ON = date(2026, 12, 22)
# 질문별로 나눈 자료는 문장마다 근거를 docs/operations/질문별_자료_근거표.md에 적는다.
_SECTIONS_REVIEWED_ON = date(2026, 12, 29)
_CORNELL = (
    "https://www.vet.cornell.edu/departments-centers-and-institutes/riney-canine-health-center"
)
_MERCK = "https://www.merckvetmanual.com"


class _SourcePage(NamedTuple):
    org: str
    url: str
    # 원문에 연도와 월만 있으면 그달 1일로 적는다.
    updated_on: date


_SOURCES = {
    "cornell-holiday": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-topics/holiday-hazards-dogs",
        date(2024, 12, 1),
    ),
    "fda-hazards": _SourcePage(
        "미국 식품의약국(FDA)",
        "https://www.fda.gov/animal-veterinary/animal-health-literacy/potentially-dangerous-items-your-pet",
        date(2023, 2, 28),
    ),
    "akc-fruits": _SourcePage(
        "미국 켄넬 클럽(AKC)",
        "https://www.akc.org/expert-advice/nutrition/fruits-vegetables-dogs-can-and-cant-eat/",
        date(2026, 12, 14),
    ),
    "akc-dates": _SourcePage(
        "미국 켄넬 클럽(AKC)",
        "https://www.akc.org/expert-advice/nutrition/can-dogs-eat-dates/",
        date(2025, 12, 4),
    ),
    "pv-fruits": _SourcePage(
        "Preventive Vet",
        "https://preventivevet.com/pets/safe-fruits-for-dogs-and-cats",
        date(2024, 7, 5),
    ),
    "petmd-cat-fruits": _SourcePage(
        "PetMD",
        "https://www.petmd.com/cat/nutrition/which-fruits-can-cats-eat",
        date(2025, 4, 22),
    ),
    "petmd-pomegranate": _SourcePage(
        "PetMD",
        "https://petmd.com/dog/nutrition/can-dogs-eat-pomegranate",
        date(2023, 9, 28),
    ),
    "dogster-persimmon": _SourcePage(
        "Dogster",
        "https://www.dogster.com/dog-nutrition/can-dogs-have-persimmons/",
        date(2026, 6, 17),
    ),
    "dogster-exotic": _SourcePage(
        "Dogster",
        "https://www.dogster.com/dog-nutrition/exotic-fruits-dogs-can-eat/",
        date(2026, 10, 14),
    ),
    "dogster-goji": _SourcePage(
        "Dogster",
        "https://www.dogster.com/dog-nutrition/can-dogs-eat-goji-berries/",
        date(2026, 10, 14),
    ),
    "dogster-durian": _SourcePage(
        "Dogster",
        "https://www.dogster.com/dog-nutrition/can-dogs-eat-durian/",
        date(2026, 10, 14),
    ),
    "dogster-passionfruit": _SourcePage(
        "Dogster",
        "https://www.dogster.com/dog-nutrition/can-dogs-eat-passionfruit",
        date(2026, 9, 9),
    ),
    "hepper-jujube": _SourcePage(
        "Hepper",
        "https://articles.hepper.com/can-dogs-eat-jujube/",
        date(2025, 12, 23),
    ),
    "kormedi-melon": _SourcePage(
        "코메디닷컴",
        "https://kormedi.com/1411502/",
        date(2022, 7, 30),
    ),
    # 원문에 날짜가 없어 확인한 날을 적는다. 검수 전 자료에만 쓴다.
    "aspca-foods": _SourcePage(
        "미국 동물학대방지협회(ASPCA)",
        "https://www.aspca.org/pet-care/aspca-poison-control/people-foods-avoid-feeding-your-pets",
        date(2026, 12, 22),
    ),
    "cornell-grape": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-information/grape-and-raisin-toxicity",
        date(2026, 10, 26),
    ),
    "merck-food-hazards": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/special-pet-topics/poisoning/food-hazards",
        date(2026, 5, 1),
    ),
    "merck-diabetes-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/hormonal-disorders-of-dogs/disorders-of-the-pancreas-in-dogs",
        date(2026, 5, 1),
    ),
    "merck-diabetes-cat": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/cat-owners/hormonal-disorders-of-cats/disorders-of-the-pancreas-in-cats",
        date(2024, 9, 1),
    ),
    "merck-ckd-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/kidney-and-urinary-tract-disorders-of-dogs/chronic-kidney-disease-in-dogs",
        date(2026, 10, 1),
    ),
    "merck-female-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/reproductive-disorders-of-dogs/reproductive-disorders-of-female-dogs",
        date(2024, 9, 1),
    ),
    "cornell-arthritis": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-topics/osteoarthritis",
        date(2025, 12, 9),
    ),
    "cornell-atopy": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-topics/atopic-dermatitis-atopy",
        date(2025, 10, 21),
    ),
    "cornell-ear": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-topics/how-clean-your-dogs-ears",
        date(2025, 10, 21),
    ),
    "cornell-ckd-cat": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/node/4058",
        date(2025, 1, 1),
    ),
    "cornell-hyperthyroid": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/node/4032",
        date(2026, 4, 30),
    ),
    "cornell-flutd": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/node/3936",
        date(2016, 10, 1),
    ),
    "cornell-hcm": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/node/4038",
        date(2025, 5, 1),
    ),
    "cornell-dental-cat": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/node/3924",
        date(2017, 6, 1),
    ),
    "cornell-fpv": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/departments-centers-and-institutes/cornell-feline-health-center/health-information/feline-health-topics/feline-panleukopenia-virus",
        date(2026, 9, 8),
    ),
    "cornell-uri": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/departments-centers-and-institutes/cornell-feline-health-center/health-information/respiratory-infections",
        date(2018, 6, 1),
    ),
    "merck-cystitis-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/kidney-and-urinary-tract-disorders-of-dogs/infectious-diseases-of-the-urinary-system-in-dogs",
        date(2026, 10, 1),
    ),
    "merck-spine-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/brain-spinal-cord-and-nerve-disorders-of-dogs/disorders-of-the-spinal-column-and-cord-in-dogs",
        date(2026, 7, 1),
    ),
    "merck-pituitary-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/hormonal-disorders-of-dogs/disorders-of-the-pituitary-gland-in-dogs",
        date(2024, 9, 1),
    ),
    "merck-thyroid-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/hormonal-disorders-of-dogs/disorders-of-the-thyroid-gland-in-dogs",
        date(2024, 9, 1),
    ),
    "merck-heart-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/heart-and-blood-vessel-disorders-of-dogs/acquired-heart-and-blood-vessel-disorders-in-dogs",
        date(2025, 11, 1),
    ),
    "merck-dental-dog": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/digestive-disorders-of-dogs/dental-disorders-of-dogs",
        date(2025, 10, 1),
    ),
    "cornell-parvo": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-topics/parvovirus-transmission-treatment",
        date(2024, 4, 1),
    ),
    "cornell-epilepsy": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-topics/idiopathic-epilepsy-dogs",
        date(2025, 4, 1),
    ),
    "cornell-gdv": _SourcePage(
        "코넬대 수의과대학",
        f"{_CORNELL}/canine-health-topics/gastric-dilatation-volvulus-gdv-or-bloat",
        date(2025, 4, 1),
    ),
    "cornell-fip": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/node/3928",
        date(2024, 1, 1),
    ),
    "cornell-asthma": _SourcePage(
        "코넬대 수의과대학",
        "https://www.vet.cornell.edu/node/4085",
        date(2014, 7, 1),
    ),
    "merck-bronchitis": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/lung-and-airway-disorders-of-dogs/tracheobronchitis-bronchitis-in-dogs",
        date(2024, 9, 1),
    ),
    "merck-trachea": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/lung-and-airway-disorders-of-dogs/tracheal-collapse-in-dogs",
        date(2024, 9, 1),
    ),
    "merck-patella": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/musculoskeletal-system/arthropathies-and-related-disorders-in-small-animals/patellar-luxation-in-dogs-and-cats",
        date(2025, 12, 1),
    ),
    "merck-heartworm": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/circulatory-system/heartworm-disease/heartworm-disease-in-dogs-cats-and-ferrets",
        date(2026, 8, 1),
    ),
    "merck-pancreas": _SourcePage(
        "MSD 수의학 매뉴얼",
        f"{_MERCK}/dog-owners/digestive-disorders-of-dogs/pancreatitis-and-other-disorders-of-the-pancreas-in-dogs",
        date(2024, 12, 1),
    ),
}


_BATCH = 50
_RETRY_WAITS = (1, 3)


def _parts(row: dict[str, Any]) -> list[str]:
    """나눈 자료는 topics.py의 칸 순서대로, 아니면 본문 하나를 준다."""
    if "sections" not in row:
        return [row["content"]]
    return [row["sections"][section.key] for section in SECTIONS[row["category"]]]


def _vectors(
    session: Session, embedder: Embedder, embedding_model: str, rows: list[dict[str, Any]]
) -> dict[str, Any]:
    """이미 넣은 글의 벡터는 다시 쓰고, 새로 넣거나 바뀐 글만 AI에 보낸다.

    도커를 켤 때마다 실행하므로, 바뀐 것이 없으면 OpenAI가 느리거나 멈춰도 서버가 켜져야 한다.
    """
    saved = session.execute(
        select(KnowledgeDocument.subject, KnowledgeChunk.content, KnowledgeChunk.embedding)
        .join(KnowledgeChunk, KnowledgeChunk.document_id == KnowledgeDocument.id)
        .where(KnowledgeChunk.embedding_model == embedding_model)
    )
    found = {f"{subject} {content}": vector for subject, content, vector in saved}
    wanted = dict.fromkeys(f"{row['subject']} {part}" for row in rows for part in _parts(row))
    new = [text for text in wanted if text not in found]
    for start in range(0, len(new), _BATCH):
        batch = new[start : start + _BATCH]
        found |= zip(batch, _embed(embedder, batch), strict=True)
    return found


def _embed(embedder: Embedder, texts: list[str]) -> list[list[float]]:
    for wait in _RETRY_WAITS:
        try:
            return embedder.embed(texts)
        except AiError as error:
            print(f"임베딩을 다시 시도합니다 ({type(error).__name__})")
            time.sleep(wait)
    return embedder.embed(texts)


def seed(session: Session, embedder: Embedder, embedding_model: str) -> int:
    """자료를 넣거나 고치고 개수를 준다. 질문별로 나눈 자료는 칸마다 조각 하나이다."""
    rows = json.loads(_DATA.read_text(encoding="utf-8"))
    vectors = _vectors(session, embedder, embedding_model, rows)
    for row in rows:
        source = _SOURCES[row["source"]]
        status = row.get("status", "reviewed")
        reviewed_on = _SECTIONS_REVIEWED_ON if "sections" in row else _REVIEWED_ON
        values = {
            "category": row["category"],
            "species": row["species"],
            "subject": row["subject"],
            "aliases": row["aliases"],
            "title": row["title"],
            "source_org": source.org,
            "source_url": source.url,
            "license_note": _LICENSE,
            "source_updated_on": source.updated_on,
            "review_status": status,
            "reviewed_by": _REVIEWER if status == "reviewed" else None,
            "reviewed_on": reviewed_on if status == "reviewed" else None,
        }
        document = session.scalar(
            select(KnowledgeDocument).where(KnowledgeDocument.doc_key == row["doc_key"])
        )
        if document is None:
            document = KnowledgeDocument(doc_key=row["doc_key"])
            session.add(document)
        for name, value in values.items():
            setattr(document, name, value)
        session.flush()
        session.execute(delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document.id))
        for index, part in enumerate(_parts(row)):
            session.add(
                KnowledgeChunk(
                    document_id=document.id,
                    chunk_index=index,
                    content=part,
                    embedding=vectors[f"{row['subject']} {part}"],
                    embedding_model=embedding_model,
                )
            )
    return len(rows)


def main() -> None:
    settings, embedder = get_settings(), get_ai_services().embedder
    is_real = isinstance(embedder, OpenAiEmbedder)
    model = settings.embedding_model if is_real else "fake"
    if is_real:  # 보호자가 기다리는 질문과 달리, 자료를 넣을 때는 오래 기다려도 된다.
        embedder = OpenAiEmbedder(settings.openai_api_key.get_secret_value(), model, timeout=30.0)
    with Session(get_engine()) as session:
        count = seed(session, embedder, model)
        session.commit()
    print(f"음식·질병 자료 {count}개를 넣었습니다 (임베딩: {model})")


if __name__ == "__main__":
    main()
