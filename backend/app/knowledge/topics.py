"""자료 카드 하나를 질문별 칸으로 나누는 규칙.

칸의 순서가 곧 knowledge_chunks.chunk_index이다. 칸이 하나뿐인 자료는 나누지 않은 자료이다.
문장은 미리 확인한 것만 쓰고, 답할 때 새로 만들지 않는다 (NFR-020, NFR-021).
"""

import re
from dataclasses import dataclass

from app.ai.schemas import KnowledgeCategory


@dataclass(frozen=True)
class Section:
    key: str
    title: str  # 답변 제목. {s}는 음식이나 질병 이름
    label: str  # 이어 묻기 버튼에 보이는 말
    ask: str  # 버튼을 누르면 보내는 말
    words: re.Pattern[str] | None  # 보호자가 직접 물었을 때 이 칸을 고르는 말


_DISEASE = (
    Section("about", "{s}, 이런 병이에요", "어떤 병이야?", "{s} 어떤 병이야?", None),
    Section(
        "signs",
        "{s}일 때 보일 수 있는 모습이에요",
        "증상이 뭐야?",
        "{s} 증상이 뭐야?",
        re.compile(r"증상|증세|신호|어떤\s*모습|어떻게\s*알"),
    ),
    Section(
        "care",
        "{s}, 이렇게 돌봐 주세요",
        "어떻게 돌봐?",
        "{s} 어떻게 돌봐?",
        re.compile(r"돌[보봐]|관리|집에서|치료|나을|낫"),
    ),
    Section(
        "vet",
        "이럴 때는 동물병원에 가 주세요",
        "언제 병원에 가?",
        "{s} 언제 병원에 가?",
        re.compile(r"언제.*병원|병원.*(?:언제|가야|가봐야|가 봐야)|응급|위급"),
    ),
)
_FOOD = (
    Section("safe", "{s} 먹어도 되는지 알려 드릴게요", "먹어도 돼?", "{s} 먹어도 돼?", None),
    Section(
        "why", "{s}, 이래서 조심해야 해요", "왜 위험해?", "{s} 왜 위험해?", re.compile(r"왜|이유")
    ),
    Section(
        "ate",
        "{s}, 먹었다면 이렇게 해 주세요",
        "먹었으면 어떻게 해?",
        "{s} 먹었으면 어떻게 해?",
        re.compile(r"먹었(?:으면|다면|을\s*때)|먹으면\s*어떻게"),
    ),
)
SECTIONS: dict[KnowledgeCategory, tuple[Section, ...]] = {"disease": _DISEASE, "food": _FOOD}


def pick_section(category: KnowledgeCategory, text: str) -> int:
    """물어본 칸의 번호. "언제 병원"을 "증상"보다 먼저 본다."""
    sections = SECTIONS[category]
    for index in range(len(sections) - 1, 0, -1):
        words = sections[index].words
        if words and words.search(text):
            return index
    return 0


def button_subject(text: str) -> tuple[KnowledgeCategory, str] | None:
    """이어 묻기 버튼이 보내는 말이면 분류와 대상을 준다. 이때는 AI를 부르지 않는다."""
    for category, sections in SECTIONS.items():
        for section in sections:
            tail = section.ask.removeprefix("{s}")
            if text.endswith(tail) and (subject := text.removesuffix(tail).strip()):
                return category, subject
    return None
