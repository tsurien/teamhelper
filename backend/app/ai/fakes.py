"""가짜 AI. 네트워크와 키 없이 항상 같은 결과를 준다. 정확도를 보여주는 코드가 아니다."""

import io
import math
import re
import uuid
import zlib
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from typing import Literal

from PIL import Image

from app.ai import korean_rules as rules
from app.ai.interfaces import EMBEDDING_DIMENSIONS, PHOTOS_PER_REVIEW, AiServices
from app.ai.schemas import (
    ActivityType,
    AlbumPageFacts,
    ExtractedActivity,
    ExtractedHealthNote,
    ExtractedMedicalItem,
    ExtractedWeight,
    KnowledgeQuestion,
    MaskedDocumentImage,
    MaskingResult,
    MedicalExtraction,
    PhotoGrouping,
    PhotoInput,
    PhotoSummary,
    PrivacyCheck,
    ProposedGroup,
    RawDocumentImage,
    RecordContext,
    RecordExtraction,
    ReportFacts,
    TimeOfDay,
)
from app.core.schemas import SearchConditions

_ACTIVITIES: dict[str, tuple[ActivityType, str]] = {
    "산책": ("walk", "산책"),
    "병원": ("vet", "병원 방문"),
    "재진": ("vet", "병원 방문"),
    "미용": ("grooming", "미용"),
    "뛰어다녔": ("walk", "산책"),
}
_NOTES: dict[str, Literal["symptom", "medication"]] = {
    "기침": "symptom",
    "구토": "symptom",
    "토했": "symptom",
    "설사": "symptom",
    "콧물": "symptom",
    "약 먹": "medication",
    "투약": "medication",
}
_TIMES: dict[str, TimeOfDay] = {"아침": "morning", "오후": "afternoon", "저녁": "evening"}
_FOODS = ("포도", "초콜릿", "초코릿", "양파", "마늘", "자일리톨", "마카다미아", "카페인", "커피")
# 물어볼 때만 자료를 찾는 음식. 먹었다는 말만으로는 경고하지 않는다.
_ASKED_FOODS = (
    "아보카도",
    "사과",
    "바나나",
    "블루베리",
    "당근",
    "수박",
    "딸기",
    "오이",
    "브로콜리",
)
_ASKED_FOODS += ("호박", "토마토", "체리", "버섯", "치즈", "삼겹살", "닭뼈", "맥주")
# 목록에 없는 음식은 "감 먹어도 돼?"처럼 먹다·주다 바로 앞의 낱말을 음식으로 본다.
_ASKED_WORD = re.compile(
    r"([가-힣]+)\s+(?:(?:조금|좀|많이|매일|가끔)\s+)?(?:먹어도|먹여도|먹이면|먹으면|줘도|주면)"
)
_NOT_FOOD = re.compile(r"^(강아지|고양이|반려|우리|얘|애|아이|이거|그거|저거|이것|그것|뭐|뭘)|약$")
# 등록된 이름이 아닌데 문장 첫머리에 나오면 다른 동물로 보는 흔한 이름. "초코 먹었어"는 음식이다.
_COMMON_NAMES = "초코|코코|콩이|보리|두부|몽이|해피|까미|뽀삐"
_OTHER_NAME = re.compile(rf"^\s*({_COMMON_NAMES})(?:이가|가|는|은|도)?\s(?!.{{0,6}}먹)")
# "친구 강아지랑 산책했어"는 등록된 아이의 산책이다.
_OTHERS_PET = re.compile(
    r"(?:친구|이웃|옆집|앞집|윗집|지인|사촌|동생|언니|누나|오빠|형)(?:네|의|이)?\s*"
    rf"(?:강아지|고양이|개|댕댕이)(?:\s*({_COMMON_NAMES}))?(?!\S*(?:랑|하고|와|과)\s)"
)
_ADVICE = re.compile(
    r"(약|용량|처방|투약).*(더|얼마|몇|줄여|늘려|끊|먹여도|먹이면)|무슨\s*병|어떤\s*병|진단해"
)
_DISEASE = re.compile(r"([가-힣]{2,})\s*(?:뭐야|뭐예요|뭐에요|뭔가요|뭔데|무엇|어떤\s*병|증상)")
_PARTICLE = re.compile(r"(이란|이라는|란|은|는|이|가|의)$")
_NUMBER = r"(\d+(?:\.\d+)?)"
_WEIGHT = re.compile(_NUMBER + r"\s*(kg|킬로|키로|그램|g)", re.IGNORECASE)
_BARE_NUMBER = re.compile(_NUMBER + r"(?![\d.]*\s*(?:분|시간|시|번|마리|살|개월|일|월|년|장))")


def _first_activity(text: str) -> tuple[ActivityType, str] | None:
    return next((found for word, found in _ACTIVITIES.items() if word in text), None)


def _weight(text: str, pet_name: str, day: date | None) -> ExtractedWeight | None:
    if match := _WEIGHT.search(text):
        unit = "g" if match[2].lower() in {"g", "그램"} else "kg"
        return ExtractedWeight(value=Decimal(match[1]), unit=unit, measured_on=day)
    # "초코 4.5", "몸무게 4.5"처럼 단위가 없으면 추측하지 않고 비워 둔다.
    if ("몸무게" in text or text.startswith(pet_name)) and (match := _BARE_NUMBER.search(text)):
        return ExtractedWeight(value=Decimal(match[1]), unit=None, measured_on=day)
    return None


def _question(text: str, foods_text: str) -> KnowledgeQuestion | None:
    food = next((word for word in _FOODS if word in foods_text), None)
    if food:
        ate = re.search(r"먹었|먹은|먹어\s*버|삼켰|주워\s*먹", text) is not None
        if ate or "?" in text or "먹어도" in text:
            return KnowledgeQuestion(category="food", subject=food, ate=ate)
    if "?" in text or "먹어도" in text:
        food = next((word for word in _ASKED_FOODS if word in foods_text), None)
        if food:
            return KnowledgeQuestion(category="food", subject=food)
        if match := _ASKED_WORD.search(foods_text):
            subject = re.sub(r"(?<=.)(을|를|은|는)$", "", match[1])
            if not _NOT_FOOD.search(subject):
                return KnowledgeQuestion(category="food", subject=subject)
    if match := _DISEASE.search(text):
        subject = _PARTICLE.sub("", match[1])
        if len(subject) >= 2:
            return KnowledgeQuestion(category="disease", subject=subject)
    return None


class FakeRecordExtractor:
    """정해 둔 낱말만 찾는다. OPENAI_API_KEY가 없을 때 화면과 저장 흐름을 시험하는 용도이다."""

    def extract(self, text: str, context: RecordContext) -> RecordExtraction:
        result = self._extract(text, context)
        result.updates = rules.find_updates(text, context)
        if removes := rules.find_removes(text, context):
            return RecordExtraction(removes=removes)
        walks = [t.number for t in context.topics if t.kind == "walk" and not t.earlier]
        parts = re.search(r"아침|저녁|오후", text)
        if result.updates and len(walks) > 1 and text.startswith("산책은") and not parts:
            result.choices = walks
        if context.open_question and (match := re.match(r"\s*(응|네|넵|예|맞아|아니)", text)):
            result.confirms = match[1] != "아니"
        return result

    def _extract(self, text: str, context: RecordContext) -> RecordExtraction:
        if _ADVICE.search(text) and ("?" in text or "돼" in text or "될까" in text):
            return RecordExtraction(asks_medical_advice=True)
        if rules.is_search(text) or (
            context.last_search
            and re.search(r"그\s*중에?|거기서", text)
            and not rules.is_past(text)
        ):
            conditions = rules.search_conditions(text, context.today, context.last_search)
            return RecordExtraction(search=conditions)

        # 반려동물 이름이 음식 이름과 같아도 이름은 음식으로 보지 않는다("포도랑 산책했어").
        without_name = text.replace(context.pet_name, "") if context.pet_name else text
        question = _question(text, without_name)
        if question and not question.ate:
            return RecordExtraction(question=question)

        # 문장마다 누구 이야기인지 나눈다. 이름이 없으면(None) 등록된 아이의 기록이다.
        others_pets: list[str] = []
        by_name: dict[str | None, list[str]] = {None: []}
        for sentence in re.split(r"(?<=[.!?\n])\s+", text):
            is_own = context.pet_name in sentence
            if not is_own and (friend := _OTHERS_PET.search(sentence)):
                others_pets.append(friend[1] or friend[0])
                continue
            named = None if is_own else _OTHER_NAME.search(sentence)
            by_name.setdefault(named[1] if named else None, []).append(sentence)
        result = self._records_of(by_name.pop(None), context)
        for name, sentences in by_name.items():
            found = self._records_of(sentences, context)
            for item in (*found.activities, *found.health_notes, *found.schedules):
                item.other_name = name
            result.activities += found.activities
            result.health_notes += found.health_notes
            result.schedules += found.schedules
            if found.weight and not result.weight:
                found.weight.other_name = name
                result.weight = found.weight
        schedules, result.question = result.schedules, question
        result.others_pets = others_pets
        if context.open_question and "언제인가요" in context.open_question:
            result.answer_date = rules.find_date(text, context.today, future=True)
        if question:
            day = rules.find_date(text, context.today)
            result.activities = [
                item for item in result.activities if item.activity_type != "other"
            ]
            result.health_notes = [
                ExtractedHealthNote(
                    note_type="other",
                    content=text,
                    noted_on=day,
                    other_name=next(iter(by_name), None),
                )
            ]
            if others_pets:
                result.health_notes = []
        has_record = bool(
            schedules
            or result.health_notes
            or result.weight
            or any(item.activity_type != "other" for item in result.activities)
        )
        says_how_long = re.search(r"\d+\s*(분|시간)", text) is not None
        result.answers_open_question = context.open_question is not None and (
            says_how_long
            or not (has_record or others_pets or "?" in text or context.pet_name in text)
        )
        if result.answers_open_question:  # 답을 새 일상 기록으로 한 번 더 저장하지 않는다.
            result.activities = [
                item for item in result.activities if item.activity_type != "other"
            ]
        return result

    def _records_of(self, sentences: list[str], context: RecordContext) -> RecordExtraction:
        schedules, rest = [], []
        for sentence in sentences:
            found = rules.find_schedules(sentence, context.today)
            schedules += found
            if not found:
                rest.append(sentence)
        result = self._records(" ".join(rest), context)
        result.schedules = schedules
        return result

    def _records(self, text: str, context: RecordContext) -> RecordExtraction:
        day = rules.find_date(text, context.today)
        if day == context.today and "오늘" not in text:
            day = None
        time_of_day = next((value for word, value in _TIMES.items() if word in text), None)
        note_type = next((kind for word, kind in _NOTES.items() if word in text), None)
        weight = _weight(text, context.pet_name, day)
        kinds = dict.fromkeys(found for word, found in _ACTIVITIES.items() if word in text)
        if not kinds and not note_type and not weight and rules.is_past(text):
            kinds = {("other", " ".join(text.split())[:60]): None}  # 하루의 장면을 그대로 남긴다.
        return RecordExtraction(
            activities=[
                ExtractedActivity(
                    activity_type=kind,
                    title=title,
                    occurred_on=day,
                    time_of_day=time_of_day,
                    tags=rules.find_tags(text),
                )
                for kind, title in kinds
            ],
            health_notes=[ExtractedHealthNote(note_type=note_type, content=text, noted_on=day)]
            if note_type
            else [],
            weight=weight,
        )


class FakeSearchParser:
    def parse(self, query: str, today: date) -> SearchConditions:
        return rules.search_conditions(query, today)


def _situation(photo: PhotoInput) -> str:
    """가로 사진은 산책, 세로 사진은 집으로 본다. 섞어 올리면 그룹 확인 화면을 시험할 수 있다."""
    try:
        with Image.open(io.BytesIO(photo.image)) as image:
            return "집에서 휴식" if image.height > image.width else "야외 산책"
    except OSError:
        return "야외 산책"


class FakePhotoReviewer:
    """situations에 사진별 상황을 넣으면 상황이 섞인 업로드를 흉내 낼 수 있다."""

    def __init__(self, situations: Mapping[uuid.UUID, str] | None = None) -> None:
        self._situations = dict(situations or {})

    def review(self, photos: Sequence[PhotoInput]) -> list[PhotoSummary]:
        if not 1 <= len(photos) <= PHOTOS_PER_REVIEW:
            raise ValueError("review takes 1 or 2 photos")
        names = [self._situations.get(photo.photo_id) or _situation(photo) for photo in photos]
        return [
            PhotoSummary(
                photo_id=photo.photo_id,
                situation=name,
                confidence=0.9,
                same_as_previous=names[index - 1] == name if index else None,
            )
            for index, (photo, name) in enumerate(zip(photos, names, strict=True))
        ]


class FakePhotoGrouper:
    def group(self, summaries: Sequence[PhotoSummary], text: str | None) -> PhotoGrouping:
        by_situation: dict[str, list[uuid.UUID]] = {}
        for summary in summaries:
            by_situation.setdefault(summary.situation, []).append(summary.photo_id)
        activity = _first_activity(text or "")
        if activity is None and text and rules.is_past(text):
            activity = ("other", text)
        return PhotoGrouping(
            groups=[
                ProposedGroup(
                    photo_ids=photo_ids,
                    label=situation,
                    content=text if index == 0 else None,
                    activity_type=activity[0] if activity and index == 0 else None,
                    activity_key="a1" if activity and index == 0 else None,
                    uncertain=len(by_situation) > 1,
                )
                for index, (situation, photo_ids) in enumerate(by_situation.items())
            ]
        )


class FakeDocumentMasker:
    def mask(self, document: RawDocumentImage, labels: Sequence[str] = ()) -> MaskingResult:
        masked = MaskedDocumentImage(image=document.image, mime_type=document.mime_type)
        return MaskingResult(masked=masked, masked_count=2 + len(labels))


class FakePrivacyChecker:
    """unresolved_labels를 넣으면 개인정보가 남은 문서를 흉내 낼 수 있다."""

    def __init__(self, unresolved_labels: Sequence[str] = ()) -> None:
        self._unresolved_labels = list(unresolved_labels)

    def check(self, masked: MaskedDocumentImage) -> PrivacyCheck:
        return PrivacyCheck(unresolved_labels=self._unresolved_labels)


class FakeMedicalDocumentExtractor:
    def extract(self, masked: MaskedDocumentImage) -> MedicalExtraction:
        return MedicalExtraction(
            visited_on=date(2026, 11, 15),
            visit_type="vaccination",
            summary="종합백신 2차 접종",
            items=[ExtractedMedicalItem(category="vaccination", name="DHPPL 2차")],
            document_type="diagnosis",
            weight_kg=Decimal("4.1"),
            uncertain=["hospital_name"],
        )


class FakeAlbumWriter:
    """기록의 첫 문장을 그대로 쓴다."""

    def write(
        self, pages: Sequence[AlbumPageFacts], pet_name: str, topic: str | None
    ) -> list[str | None]:
        texts = [page.record or next(iter(page.comments), None) for page in pages]
        return [re.split(r"(?<=[.!?])\s+|\n", text.strip())[0] if text else None for text in texts]


class FakeReportWriter:
    def write(self, facts: ReportFacts) -> str | None:
        return None


class FakeReplyWriter:
    """문장을 짓지 않는다. 서버의 정해진 문장이 나간다."""

    def write(
        self, text: str, turns: Sequence[str], pet_name: str, *, saved: Sequence[str]
    ) -> str | None:
        return None


class FakeEmbedder:
    """글자 두 개씩 묶어 벡터를 만든다. 같은 낱말이 많을수록 가깝다. 뜻은 이해하지 못한다."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [_bigram_vector(text) for text in texts]


def _bigram_vector(text: str) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    compact = "".join(text.split())
    for index in range(max(len(compact) - 1, 1)):
        vector[zlib.crc32(compact[index : index + 2].encode()) % EMBEDDING_DIMENSIONS] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [value / norm for value in vector]


def fake_ai_services() -> AiServices:
    return AiServices(
        record_extractor=FakeRecordExtractor(),
        search_parser=FakeSearchParser(),
        photo_reviewer=FakePhotoReviewer(),
        photo_grouper=FakePhotoGrouper(),
        document_masker=FakeDocumentMasker(),
        privacy_checker=FakePrivacyChecker(),
        medical_extractor=FakeMedicalDocumentExtractor(),
        album_writer=FakeAlbumWriter(),
        reply_writer=FakeReplyWriter(),
        report_writer=FakeReportWriter(),
        embedder=FakeEmbedder(),
    )
