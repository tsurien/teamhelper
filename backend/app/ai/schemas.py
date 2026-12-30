"""AI 입력·출력 형식. 프롬프트와 모델이 바뀌어도 이 형식은 그대로 둔다.

AI에는 처리에 필요한 값만 넘긴다. 회원 ID, 이메일, 파일 경로는 넣지 않는다.
"""

import re
import uuid
from datetime import date, time
from decimal import Decimal
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, BeforeValidator, Field, model_validator

from app.core.schemas import SearchConditions

_CLOCK = re.compile(r"(\d{1,2}):([0-5]\d)(?::[0-5]\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?")


def _clock(value: Any) -> Any:
    """AI가 시각 칸에 "아침"처럼 시각이 아닌 말을 쓰면 비워 둔다. 시각을 추측하지 않는다."""
    if not isinstance(value, str):
        return value
    found = _CLOCK.fullmatch(value.strip())
    if found is None or int(found[1]) > 23:
        return None
    return time(int(found[1]), int(found[2]))


Clock = Annotated[time | None, BeforeValidator(_clock)]


def _weight(value: Any) -> Any:
    """AI가 몸무게 칸에 숫자가 아닌 말을 쓰면 몸무게만 버린다. 나머지 기록까지 잃지 않는다."""
    if not isinstance(value, dict):
        return value
    found = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(kg|g)?\s*", str(value.get("value")), re.IGNORECASE)
    if found is None:
        return None
    unit = value.get("unit") or (found[2].lower() if found[2] else None)
    return {**value, "value": found[1], "unit": unit}


ActivityType = Literal["walk", "vet", "grooming", "other"]
TimeOfDay = Literal["morning", "afternoon", "evening"]
Species = Literal["dog", "cat"]
KnowledgeCategory = Literal["food", "disease"]
ScheduleType = Literal[
    "vet",
    "medication",
    "vaccination",
    "grooming",
    "hygiene",
    "walk",
    "exercise",
    "care",
    "training",
    "outing",
    "other",
]


# --- 기록 추출 ---


_MAX_ITEMS = 10
_MAX_SUBJECT = 30


SlotName = Literal["duration", "place", "date", "time", "detail", "since", "weight"]


class Topic(BaseModel):
    """지금 이야기하고 있는 저장된 기록. 번호로만 가리킨다."""

    number: int
    kind: str  # walk, vet, grooming, schedule, symptom, undated_schedule
    title: str
    filled: dict[str, str] = Field(default_factory=dict)
    missing: list[SlotName] = Field(default_factory=list)
    earlier: bool = False  # 조금 지난 기록. 콕 집어 말할 때만 고친다.


class SlotUpdate(BaseModel):
    """이미 있는 기록의 칸을 채우거나 고친다. value가 None이면 모르거나 말하고 싶지 않다는 뜻이다."""

    topic: int
    slot: SlotName
    value: str | None


class RecordContext(BaseModel):
    """추출에 필요한 배경. today는 '어제' 같은 말을 날짜로 바꿀 때 쓰는 한국 날짜이다."""

    today: date
    pet_name: str
    species: Species
    # 되묻는 중이거나 이어서 물은 질문이 있으면 그 질문. 답인지 새 이야기인지 구분할 때 쓴다.
    open_question: str | None = None
    # 이 대화에서 마지막으로 찾은 조건. "그중에 바다만"처럼 이어서 찾을 때 쓴다.
    last_search: SearchConditions | None = None
    # 바로 앞의 대화("보호자: ...", "크럼비: ...")와 지금 이야기하고 있는 기록
    turns: list[str] = Field(default_factory=list)
    topics: list[Topic] = Field(default_factory=list)


class _OwnRecord(BaseModel):
    # 등록된 이름과 다르고 누구인지 알 수 없는 이름으로 말한 기록이면 그 이름. 저장하기 전에 확인한다.
    other_name: str | None = None


class ExtractedActivity(_OwnRecord):
    activity_type: ActivityType
    title: str = Field(max_length=60)
    description: str | None = None
    occurred_on: date | None = None  # 말하지 않았으면 None. 서버가 게시일로 채운다.
    time_of_day: TimeOfDay | None = None
    occurred_time: Clock = None
    tags: list[str] = Field(default_factory=list)  # 글에 나온 장소·사물·상황


class ExtractedHealthNote(_OwnRecord):
    note_type: Literal["symptom", "medication", "other"]
    content: str
    noted_on: date | None = None


class ExtractedWeight(_OwnRecord):
    value: Decimal
    unit: Literal["kg", "g"] | None  # 단위를 말하지 않았으면 None. 추측하지 않고 되묻는다.
    measured_on: date | None = None


SaidWeight = Annotated[ExtractedWeight | None, BeforeValidator(_weight)]


class ExtractedSchedule(_OwnRecord):
    """앞으로의 일정. 하루에 두 번이면 시각마다 나눠 2개로 준다."""

    title: str = Field(max_length=60)
    schedule_type: ScheduleType
    starts_on: date | None = None  # 날짜도 반복도 말하지 않았으면 None. 서버가 되묻는다.
    start_time: Clock = None
    rrule: str | None = None  # RFC 5545. FREQ, INTERVAL, BYDAY, BYMONTHDAY만 쓴다.
    ends_on: date | None = None


class KnowledgeQuestion(BaseModel):
    category: KnowledgeCategory
    subject: str
    ate: bool = False  # 실제로 먹었거나 먹은 것으로 의심되면 True


class RecordExtraction(BaseModel):
    activities: list[ExtractedActivity] = Field(default_factory=list)
    health_notes: list[ExtractedHealthNote] = Field(default_factory=list)
    weight: SaidWeight = None
    question: KnowledgeQuestion | None = None
    # question에 적은 것 말고도 먹었거나 먹은 것으로 의심되는 위험한 음식
    more_eaten: list[str] = Field(default_factory=list)
    schedules: list[ExtractedSchedule] = Field(default_factory=list)
    # 남의 동물인 것이 분명한 이름이나 말("초코", "친구 강아지"). 그 기록은 위에 넣지 않는다.
    others_pets: list[str] = Field(default_factory=list)
    # 사진·기록 찾기. 이어서 찾는 말이면 이전 조건까지 합친 전체 조건을 준다.
    search: SearchConditions | None = None
    # 진단, 처방, 투약량을 정해 달라는 요청. 답하지 않고 병원에 묻도록 안내한다.
    asks_medical_advice: bool = False
    answers_open_question: bool = False
    # open_question이 날짜를 묻고 있을 때 답한 날짜
    answer_date: date | None = None
    updates: list[SlotUpdate] = Field(default_factory=list)
    removes: list[int] = Field(default_factory=list)  # 없던 일로 해 달라고 한 topics의 번호
    choices: list[int] = Field(default_factory=list)  # 어느 것인지 알 수 없을 때 후보의 번호
    confirms: bool | None = None  # open_question에 그렇다고 했는지, 아니라고 했는지

    @model_validator(mode="after")
    def _keep_reasonable(self) -> Self:
        """한마디에서 기록이 수십 개 나오면 속았거나 잘못 읽은 것이다. 앞의 것만 남긴다."""
        for name in (
            "activities",
            "health_notes",
            "more_eaten",
            "schedules",
            "others_pets",
            "updates",
        ):
            if len(items := getattr(self, name)) > _MAX_ITEMS:
                object.__setattr__(self, name, items[:_MAX_ITEMS])
        if self.question and len(self.question.subject) > _MAX_SUBJECT:
            object.__setattr__(self, "question", None)
        return self


# --- 사진 검수와 그룹 나누기 ---


class PhotoInput(BaseModel):
    """검수할 사진. 위치·기기 정보를 지운 이미지만 넣는다."""

    photo_id: uuid.UUID
    image: bytes = Field(repr=False)
    mime_type: str


class PhotoSummary(BaseModel):
    """사진 1장의 짧은 요약. 추정값이며 저장하면 지운다 (DB 설계서 6.2 photos.analysis)."""

    photo_id: uuid.UUID
    situation: str = Field(max_length=100)
    confidence: float = Field(ge=0, le=1)
    time_hint: str | None = None
    same_as_previous: bool | None = None
    scene: Literal["outdoor", "home", "clinic", "salon", "unknown"] = "unknown"
    # 사진을 보고 건네는 한마디. 사진을 저장할 때 한 번 쓰고 나머지 추정값과 함께 지운다.
    remark: str | None = Field(default=None, max_length=100)


class ProposedGroup(BaseModel):
    photo_ids: list[uuid.UUID] = Field(min_length=1)
    label: str
    content: str | None = None
    activity_type: ActivityType | None = None
    activity_key: str | None = None
    uncertain: bool


class PhotoGrouping(BaseModel):
    """그룹이 1개이고 uncertain이 False일 때만 확인 없이 저장할 수 있다."""

    groups: list[ProposedGroup] = Field(min_length=1)


# --- 앨범 문구 ---


class AlbumPageFacts(BaseModel):
    """한 쪽에 넣을 저장된 기록. 문구는 여기에 있는 사실로만 쓴다."""

    day: date
    record: str | None = None  # 게시물 글
    activity: str | None = None  # 활동 제목과 내용
    comments: list[str] = Field(default_factory=list)  # 사진 설명


class ReportRecord(BaseModel):
    """day가 다르면 다른 날의 일이다. 한 주면 요일, 한 달이면 날짜."""

    day: str
    text: str


class ReportFacts(BaseModel):
    """리포트 한마디에 쓸 수 있는 사실. 여기에 없는 일은 쓰지 않는다."""

    period: Literal["week", "month"]
    pet_name: str
    walks: int
    walk_minutes: int | None
    place: str | None
    groomings: int
    records: list[ReportRecord]
    previous: str | None = None  # 지난번 한마디. 표현이 겹치지 않게 하는 데만 쓴다.


# --- 진료 문서 ---


class RawDocumentImage(BaseModel):
    """보호자가 올린 원본. 외부로 보내지 않는다."""

    image: bytes = Field(repr=False)
    mime_type: str


class MaskedDocumentImage(BaseModel):
    """개인정보를 가린 이미지. 외부 추출 AI에는 이 형식만 넘길 수 있다."""

    image: bytes = Field(repr=False)
    mime_type: str


class MaskingResult(BaseModel):
    masked: MaskedDocumentImage
    masked_count: int = Field(ge=0)


class PrivacyCheck(BaseModel):
    """가린 뒤에도 남은 위험. 하나라도 있으면 외부로 보내지 않는다."""

    unresolved_labels: list[str] = Field(default_factory=list)

    @property
    def is_safe(self) -> bool:
        return not self.unresolved_labels


class ExtractedMedicalItem(BaseModel):
    category: Literal["test", "prescription", "vaccination", "finding"]
    name: str
    value: str | None = None
    unit: str | None = None
    note: str | None = None


class MedicalExtraction(BaseModel):
    """읽지 못한 값은 추측하지 않고 None으로 두며 uncertain에 필드 이름을 적는다."""

    visited_on: date | None = None
    hospital_name: str | None = None
    visit_type: Literal["consultation", "test", "prescription", "vaccination"] | None = None
    summary: str | None = None
    items: list[ExtractedMedicalItem] = Field(default_factory=list)
    document_type: Literal["diagnosis", "test_result", "prescription", "other"] | None = None
    weight_kg: Decimal | None = None
    uncertain: list[str] = Field(default_factory=list)


# --- 지식 검색 (RAG) ---


class KnowledgeQuery(BaseModel):
    """종, 대상, 일반적인 상황만 담는다. 반려동물 이름이나 건강 기록은 넣지 않는다."""

    category: KnowledgeCategory
    species: Species
    subject: str
    context: str | None = None


class KnowledgeHit(BaseModel):
    document_id: uuid.UUID
    title: str
    content: str
    source_org: str
    source_url: str
    source_updated_on: date
    score: float
    # 질문별로 나눈 자료에 있는 칸의 수와, content가 몇 번째 칸인지
    section_count: int = 1
    section: int = 0
