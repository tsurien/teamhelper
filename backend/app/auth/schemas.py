"""계정·인증 응답 모델 (API 설계서 6.2)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Provider = Literal["kakao", "google"]
OAuthMode = Literal["login", "reauth"]


class Me(BaseModel):
    """내 계정 (6.2)"""

    id: uuid.UUID
    provider: Provider
    provider_email: str | None
    pet_id: uuid.UUID | None
    created_at: datetime


class DevLogin(BaseModel):
    """개발용 로그인 요청. 이름이 같으면 같은 시험 회원으로 로그인한다."""

    provider: Provider = "kakao"
    name: str = Field(default="tester", pattern=r"^[a-z0-9-]{1,30}$")


class NotificationSettings(BaseModel):
    """알림 설정 (6.3)"""

    email: str | None
    email_verified: bool
    email_enabled: bool


class NotificationEmailUpdate(BaseModel):
    """알림용 이메일 등록·변경 요청 (API-012)"""

    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            max_length=254,
            pattern=r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$",
        ),
    ]


class NotificationSettingsUpdate(BaseModel):
    """알림 설정 변경 요청 (API-013)"""

    email_enabled: bool


class EmailVerificationToken(BaseModel):
    """알림용 이메일 수신 확인 요청 (API-014)"""

    token: Annotated[str, StringConstraints(min_length=1, max_length=200)]


class WithdrawalRequest(BaseModel):
    """회원 탈퇴 요청 (API-015)"""

    confirm: Literal[True] = Field(description="복구할 수 없음을 확인했는지")
