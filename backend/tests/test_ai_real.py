"""OpenAI 요청 형식, 서버 안 개인정보 검사, AI 선택 테스트. 실제 OpenAI는 부르지 않는다."""

import io
import json
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import httpx2
import pytest
from openai import OpenAI
from PIL import Image, ImageDraw, ImageFont

from app.ai import local_ocr, provider
from app.ai.errors import AiTimeoutError, AiUnavailableError
from app.ai.fakes import FakeMedicalDocumentExtractor
from app.ai.food_safety import FoodSafeRecords
from app.ai.graph import GraphRecordExtractor, steps
from app.ai.openai_client import OpenAiClient, strict_schema
from app.ai.openai_services import (
    AlbumTextAnswer,
    OpenAiAlbumWriter,
    OpenAiMedicalExtractor,
    OpenAiPhotoGrouper,
    OpenAiPhotoReviewer,
    OpenAiRecordExtractor,
    PhotoGroupAnswer,
    PhotoReviewAnswer,
)
from app.ai.schemas import (
    AlbumPageFacts,
    MedicalExtraction,
    PhotoInput,
    PhotoSummary,
    RawDocumentImage,
    RecordContext,
    RecordExtraction,
)
from app.core.config import get_settings
from app.core.schemas import SearchConditions

CONTEXT = RecordContext(today=date(2026, 12, 22), pet_name="초코", species="dog")
CLIENT = OpenAiClient("sk-secret", "gpt-6-luna")
FONT = Path(__file__).parents[1] / "app/assets/fonts/NanumGothic-Regular.ttf"
Answer = Callable[[Any], list[dict[str, Any]]]


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> Answer:
    def use(result: Any, status: int = 200) -> list[dict[str, Any]]:
        calls: list[dict[str, Any]] = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            assert request.url.path == "/v1/responses"
            calls.append(json.loads(request.content))
            if isinstance(result, Exception):
                raise result
            part = {"type": "output_text", "text": json.dumps(result), "annotations": []}
            body = {
                "id": "resp_1",
                "object": "response",
                "status": "completed",
                "output": [
                    {"id": "rs_1", "type": "reasoning", "summary": []},
                    {
                        "id": "msg_1",
                        "type": "message",
                        "role": "assistant",
                        "status": "completed",
                        "content": [part],
                    },
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
            }
            return httpx2.Response(status, json=body)

        transport = httpx2.Client(transport=httpx2.MockTransport(handle))
        sdk = OpenAI(api_key="sk-secret", max_retries=0, http_client=transport)
        monkeypatch.setattr(CLIENT, "_sdk", sdk)
        return calls

    return use


@pytest.mark.parametrize(
    "model",
    [
        RecordExtraction,
        SearchConditions,
        PhotoReviewAnswer,
        PhotoGroupAnswer,
        MedicalExtraction,
        AlbumTextAnswer,
        steps.Plan,
        *(answer for _, answer in steps.BRANCHES.values()),
    ],
)
def test_schema_is_strict(model: type):
    def check(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                check(item)
        elif isinstance(node, dict):
            assert not {"default", "maxLength", "pattern"} & set(node)
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for name, value in node.items():
                for item in value.values() if name in ("properties", "$defs") else [value]:
                    check(item)

    check(strict_schema(model))


def test_record_request_is_not_stored(answer: Answer):
    calls = answer({"activities": [{"activity_type": "walk", "title": "산책"}]})
    result = OpenAiRecordExtractor(CLIENT).extract("산책했어", CONTEXT)
    assert result.activities[0].title == "산책"
    assert calls[0]["store"] is False and calls[0]["text"]["format"]["strict"] is True
    assert "sk-secret" not in json.dumps(calls[0])


@pytest.mark.parametrize(
    ("result", "status", "error"),
    [
        (httpx2.ReadTimeout("x"), 200, AiTimeoutError),
        (httpx2.ConnectError("x"), 200, AiUnavailableError),
        ({}, 401, AiUnavailableError),
        ({"activities": [{"activity_type": "nap", "title": "낮잠"}]}, 200, AiUnavailableError),
    ],
)
def test_failure_does_not_leak_content(
    result: Any, status: int, error: type, answer: Answer, caplog: pytest.LogCaptureFixture
):
    answer(result, status)
    with pytest.raises(error):
        OpenAiRecordExtractor(CLIENT).extract("비밀 이야기", CONTEXT)
    assert "비밀" not in caplog.text and "sk-secret" not in caplog.text


def _photo(width: int) -> PhotoInput:
    output = io.BytesIO()
    Image.new("RGB", (width, 40), "red").save(output, "JPEG")
    return PhotoInput(photo_id=uuid.uuid4(), image=output.getvalue(), mime_type="image/jpeg")


def test_photo_answers_must_match(answer: Answer):
    photos = [_photo(2048), _photo(50)]
    item = {"situation": "공원", "confidence": 1.4, "time_hint": None, "same_as_previous": True}
    item |= {"scene": "outdoor", "remark": "신나게 달리고 있네요!"}
    answer({"photos": [item | {"number": 1}, item | {"number": 2}]})
    found = OpenAiPhotoReviewer(CLIENT).review(photos)
    assert [row.photo_id for row in found] == [photo.photo_id for photo in photos]
    assert (found[0].confidence, found[0].same_as_previous) == (1, None)
    answer({"photos": [item | {"number": 1}]})
    with pytest.raises(AiUnavailableError):
        OpenAiPhotoReviewer(CLIENT).review(photos)


def test_group_text_must_be_the_owners(answer: Answer):
    summaries = [
        PhotoSummary(photo_id=uuid.uuid4(), situation="공원", confidence=1) for _ in range(3)
    ]
    group = {"label": "공원", "activity_type": None, "activity_key": None, "uncertain": False}
    answer(
        {
            "groups": [
                group | {"photo_numbers": [2, 1], "content": "공원에서 뛰었어"},
                group | {"photo_numbers": [3], "content": "행복해 보인다"},
            ]
        }
    )
    grouper = OpenAiPhotoGrouper(CLIENT)
    first, second = grouper.group(summaries, "공원에서 뛰었어. 집에서 잤어").groups
    assert first.photo_ids == [summaries[0].photo_id, summaries[1].photo_id]
    assert first.uncertain and first.content == "공원에서 뛰었어" and second.content is None
    answer({"groups": [group | {"photo_numbers": [1, 1, 2], "content": None}]})
    with pytest.raises(AiUnavailableError):
        grouper.group(summaries, None)


def test_album_caption_count_must_match(answer: Answer):
    answer({"captions": ["하나"]})
    page = AlbumPageFacts(day=date(2026, 12, 1), record="산책")
    with pytest.raises(AiUnavailableError):
        OpenAiAlbumWriter(CLIENT).write([page, page], "초코", None)


def test_document_is_never_sent_without_local_check(settings_env: pytest.MonkeyPatch):
    settings_env.setenv("OPENAI_API_KEY", "sk-secret")
    get_settings.cache_clear()
    choose = provider.get_ai_services.__wrapped__
    settings_env.setattr(local_ocr, "is_available", lambda: False)
    services = choose()
    assert isinstance(services.record_extractor, GraphRecordExtractor)
    settings_env.setenv("AI_FLOW", "single")
    get_settings.cache_clear()
    assert isinstance(choose().record_extractor, FoodSafeRecords)
    assert isinstance(services.medical_extractor, FakeMedicalDocumentExtractor)
    settings_env.setattr(local_ocr, "is_available", lambda: True)
    services = choose()
    assert isinstance(services.medical_extractor, OpenAiMedicalExtractor)
    assert isinstance(services.privacy_checker, local_ocr.LocalPrivacyChecker)


# --- 서버 안 개인정보 검사 ---


def _document(*lines: str) -> RawDocumentImage:
    image = Image.new("RGB", (1500, 200 + 130 * len(lines)), "white")
    draw, font = ImageDraw.Draw(image), ImageFont.truetype(FONT, 38)
    for index, line in enumerate(lines):
        draw.text((150, 100 + index * 130), line, font=font, fill="black")
    output = io.BytesIO()
    image.save(output, "JPEG", quality=90)
    return RawDocumentImage(image=output.getvalue(), mime_type="image/jpeg")


needs_ocr = pytest.mark.skipif(not local_ocr.is_available(), reason="tesseract 한국어가 없음")


@needs_ocr
def test_personal_data_stops_until_it_is_masked():
    document = _document(
        "보호자 성명 : 김지수",
        "주소 : 서울특별시 마포구 월드컵로 12길 34",
        "연락처 : 010-1234-5678",
        "동물명 : 초코",
        "진료일자 : 2027년 1월 12일",
        "진단명 : 기관지염",
        "행복동물병원   수의사 : 박민준",
    )
    masker, checker = local_ocr.LocalDocumentMasker(), local_ocr.LocalPrivacyChecker()
    first = masker.mask(document)
    left = checker.check(first.masked)
    assert first.masked_count == 1 and set(left.unresolved_labels) == {"이름", "주소"}
    second = masker.mask(document, left.unresolved_labels)
    assert checker.check(second.masked).is_safe
    read = local_ocr.LocalMedicalExtractor().extract(second.masked)
    assert read.hospital_name == "행복동물병원" and read.summary == "진단명: 기관지염"


@needs_ocr
def test_unreadable_document_is_not_safe():
    check = local_ocr.LocalPrivacyChecker().check(
        local_ocr.LocalDocumentMasker().mask(_document("")).masked
    )
    assert check.unresolved_labels == [local_ocr.UNREADABLE]


@pytest.mark.parametrize(
    ("said", "saved"),
    [("아침", None), ("", None), ("25:00", None), ("8:05", "08:05:00"), ("15:00:00Z", "15:00:00")],
)
def test_words_in_a_time_field_do_not_lose_the_record(said: str, saved: str | None, answer: Answer):
    item = {"title": "아침 약", "schedule_type": "medication", "start_time": said}
    answer({"schedules": [item]})
    result = OpenAiRecordExtractor(CLIENT).extract("아침마다 약 먹여야 해", CONTEXT)
    found = result.schedules[0].start_time
    assert (found and found.isoformat()) == saved


def test_log_names_the_field_but_not_the_content(answer: Answer, caplog: pytest.LogCaptureFixture):
    answer({"activities": [{"activity_type": "비밀", "title": "산책"}]})
    with pytest.raises(AiUnavailableError):
        OpenAiRecordExtractor(CLIENT).extract("산책했어", CONTEXT)
    assert "activities.0.activity_type" in caplog.text and "비밀" not in caplog.text
