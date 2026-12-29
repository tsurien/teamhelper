"""API가 쓸 AI를 고르는 곳. OPENAI_API_KEY가 없으면 낱말만 찾는 가짜 AI로 동작한다."""

from dataclasses import replace
from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.ai import local_ocr
from app.ai.fakes import fake_ai_services
from app.ai.food_safety import FoodSafeRecords
from app.ai.graph import GraphRecordExtractor
from app.ai.interfaces import AiServices
from app.ai.openai_client import OpenAiClient
from app.ai.openai_embedder import OpenAiEmbedder
from app.ai.openai_services import (
    OpenAiAlbumWriter,
    OpenAiMedicalExtractor,
    OpenAiPhotoGrouper,
    OpenAiPhotoReviewer,
    OpenAiRecordExtractor,
    OpenAiReplyWriter,
    OpenAiReportWriter,
    OpenAiSearchParser,
)
from app.core.config import get_settings


@lru_cache
def get_ai_services() -> AiServices:
    services = fake_ai_services()
    settings = get_settings()
    has_ocr = local_ocr.is_available()
    if has_ocr:
        services = replace(
            services,
            document_masker=local_ocr.LocalDocumentMasker(),
            privacy_checker=local_ocr.LocalPrivacyChecker(),
            medical_extractor=local_ocr.LocalMedicalExtractor(),
        )
    if settings.openai_api_key is None:
        return services

    key = settings.openai_api_key.get_secret_value()
    client = OpenAiClient(key, settings.ai_model)
    services = replace(
        services,
        # 일정, 사진 찾기, 다른 이름 확인까지 한 번에 뽑는다. 위험 음식은 규칙으로 한 번 더 본다.
        record_extractor=GraphRecordExtractor(client)
        if settings.ai_flow == "graph"
        else FoodSafeRecords(OpenAiRecordExtractor(client)),
        search_parser=OpenAiSearchParser(client),
        photo_reviewer=OpenAiPhotoReviewer(client),
        photo_grouper=OpenAiPhotoGrouper(client),
        album_writer=OpenAiAlbumWriter(client),
        reply_writer=OpenAiReplyWriter(client),
        report_writer=OpenAiReportWriter(client),
        embedder=OpenAiEmbedder(key, settings.embedding_model),
    )
    # 서버 안에서 개인정보를 검사할 수 없으면 진료 문서를 외부로 보내지 않는다.
    if has_ocr:
        services = replace(services, medical_extractor=OpenAiMedicalExtractor(client))
    return services


AiDep = Annotated[AiServices, Depends(get_ai_services)]
