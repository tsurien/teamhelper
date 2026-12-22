"""계정·인증 API (API-003~007, 011~014)."""

import hmac
import logging
import secrets
import uuid
from typing import Annotated

import jwt
from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse

from app.auth import cookies, notification_email, service, withdrawal
from app.auth.examples import ME
from app.auth.providers import (
    ProviderError,
    SocialProfile,
    authorize_url,
    fetch_profile,
)
from app.auth.schemas import (
    DevLogin,
    EmailVerificationToken,
    Me,
    NotificationEmailUpdate,
    NotificationSettings,
    NotificationSettingsUpdate,
    OAuthMode,
    Provider,
    WithdrawalRequest,
)
from app.core import tokens
from app.core.config import get_settings
from app.core.db import SessionDep
from app.core.errors import ApiError, error_responses
from app.core.security import (
    CSRF_COOKIE,
    REFRESH_COOKIE,
    CurrentLogin,
    CurrentUser,
    authenticate,
    check_csrf,
)
from app.core.storage import StorageDep
from app.core.stub import example

logger = logging.getLogger("crumbie.auth")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
me_router = APIRouter(prefix="/api/v1/me", tags=["auth"])
verification_router = APIRouter(prefix="/api/v1/notification-email-verifications", tags=["auth"])

# 인증을 마친 뒤 이동할 화면
_LOGIN_PAGE, _HOME_PAGE, _PET_PAGE, _ACCOUNT_PAGE = "/login", "/", "/account/pets", "/account"


@router.post(
    "/refresh",
    status_code=204,
    summary="로그인 연장 (API-003)",
    responses=error_responses("unauthorized", "csrf_failed", access="PUBLIC"),
)
def refresh(request: Request, response: Response, session: SessionDep) -> None:
    refresh_token = request.cookies.get(REFRESH_COOKIE)
    if not refresh_token:
        raise ApiError("unauthorized")
    check_csrf(request)
    issued = service.rotate(session, refresh_token)
    # 다른 탭이 들고 있는 값이 무효가 되지 않도록 CSRF 값은 그대로 쓴다.
    cookies.set_login(response, issued, request.cookies[CSRF_COOKIE])


@router.post(
    "/logout",
    status_code=204,
    summary="로그아웃 (API-004)",
    responses=error_responses(access="USER", writes=True),
)
def logout(login: CurrentLogin, response: Response, session: SessionDep) -> None:
    service.revoke(session, login.session_id)
    cookies.clear_login(response)


def _finish(page: str, result: str) -> RedirectResponse:
    response = RedirectResponse(f"{page}?result={result}", status_code=302)
    cookies.clear_state(response)
    return response


def _reauthenticated(user_id: uuid.UUID) -> RedirectResponse:
    response = _finish(_ACCOUNT_PAGE, "reauthenticated")
    token = tokens.sign("reauth", {"sub": str(user_id)}, cookies.REAUTH_LIFETIME)
    cookies.set_reauth(response, token)
    return response


@router.get(
    "/oauth/{provider}/start",
    status_code=302,
    response_class=RedirectResponse,
    summary="소셜 인증 시작 (API-005)",
    responses=error_responses("unauthorized", "token_expired", access="PUBLIC"),
)
def start_oauth(
    provider: Provider,
    request: Request,
    session: SessionDep,
    mode: Annotated[OAuthMode, Query()] = "login",
) -> RedirectResponse:
    claims = {
        "provider": provider,
        "mode": mode,
        "state": secrets.token_urlsafe(32),
        "nonce": secrets.token_urlsafe(32),
    }
    if mode == "reauth":
        user = authenticate(request, session).user
        if service.provider_of(session, user.id) != provider:
            return _finish(_ACCOUNT_PAGE, "provider_error")
        if get_settings().dev_login_enabled and service.is_dev_member(session, user.id):
            # 개발용 회원은 소셜 계정이 없으므로 확인을 마친 것으로 본다.
            return _reauthenticated(user.id)
        claims["sub"] = str(user.id)
    try:
        url = authorize_url(provider, claims["state"], claims["nonce"], mode == "reauth")
    except ProviderError as exc:
        logger.warning("%s login is not available: %s", provider, exc)
        return _finish(_LOGIN_PAGE if mode == "login" else _ACCOUNT_PAGE, "provider_error")
    response = RedirectResponse(url, status_code=302)
    cookies.set_state(response, tokens.sign("oauth_state", claims, cookies.STATE_LIFETIME))
    return response


@router.get(
    "/oauth/{provider}/callback",
    status_code=302,
    response_class=RedirectResponse,
    summary="소셜 인증 결과 처리 (API-006)",
    responses=error_responses(access="PUBLIC"),
)
def finish_oauth(
    provider: Provider,
    request: Request,
    session: SessionDep,
    state: Annotated[str, Query(description="시작할 때 만든 위조 확인 값")],
    code: Annotated[str | None, Query(description="성공 시 제공자가 준 인증 코드")] = None,
    error: Annotated[str | None, Query(description="취소·실패 시 제공자가 준 오류")] = None,
) -> RedirectResponse:
    """취소와 오류에서는 계정과 세션을 만들지 않는다."""
    try:
        started = tokens.verify("oauth_state", request.cookies.get(cookies.STATE_COOKIE, ""))
        valid = started["provider"] == provider and hmac.compare_digest(
            started["state"].encode(), state.encode()
        )
    except jwt.InvalidTokenError:
        valid = False
    if not valid:
        return _finish(_LOGIN_PAGE, "provider_error")

    reauth = started["mode"] == "reauth"
    failure_page = _ACCOUNT_PAGE if reauth else _LOGIN_PAGE
    if error == "access_denied":
        return _finish(failure_page, "cancelled")
    try:
        if error or not code:
            raise ProviderError("provider returned an error")
        profile = fetch_profile(provider, code, started["nonce"])
        if reauth:
            user_id = uuid.UUID(started["sub"])
            if not service.owns_identity(session, user_id, profile):
                raise ProviderError("different account")
            return _reauthenticated(user_id)
        issued, is_new = service.sign_in(session, profile)
    except (ProviderError, ApiError) as exc:
        reason = exc.code if isinstance(exc, ApiError) else str(exc)
        logger.warning("%s login failed: %s", provider, reason)
        return _finish(failure_page, "provider_error")

    response = _finish(_PET_PAGE, "signed_up") if is_new else _finish(_HOME_PAGE, "logged_in")
    cookies.set_login(response, issued)
    return response


@router.post(
    "/dev-login",
    status_code=204,
    summary="개발용 로그인 (DEV_LOGIN_ENABLED를 켰을 때만)",
    include_in_schema=get_settings().dev_login_enabled,
    responses=error_responses("not_found", access="PUBLIC"),
)
def dev_login(body: DevLogin, response: Response, session: SessionDep) -> None:
    if not get_settings().dev_login_enabled:
        raise ApiError("not_found")
    # 실제 제공자 회원 ID에는 콜론이 없으므로 진짜 회원과 겹치지 않는다.
    profile = SocialProfile(body.provider, f"{service.DEV_PREFIX}{body.name}", None)
    issued, _ = service.sign_in(session, profile)
    cookies.set_login(response, issued)


@me_router.post(
    "/withdrawal",
    status_code=202,
    summary="회원 탈퇴 (API-015)",
    responses=error_responses(
        "validation_error", "reauthentication_required", access="USER", writes=True
    ),
)
def withdraw(
    body: WithdrawalRequest,
    request: Request,
    response: Response,
    user: CurrentUser,
    session: SessionDep,
    storage: StorageDep,
) -> None:
    """가입한 소셜 계정으로 5분 안에 본인 확인을 마쳐야 한다."""
    try:
        proof = tokens.verify("reauth", request.cookies.get(cookies.REAUTH_COOKIE, ""))
    except jwt.InvalidTokenError:
        raise ApiError("reauthentication_required") from None
    if proof["sub"] != str(user.id):
        raise ApiError("reauthentication_required")
    withdrawal.start(session, storage, user)
    cookies.clear_login(response)


@me_router.get(
    "",
    response_model=Me,
    summary="내 계정 조회 (API-007)",
    responses={200: example(ME), **error_responses(access="USER")},
)
def read_me(user: CurrentUser, session: SessionDep) -> Me:
    return service.read_me(session, user)


@me_router.get(
    "/notification-settings",
    response_model=NotificationSettings,
    summary="알림 설정 조회 (API-011)",
    responses=error_responses(access="USER"),
)
def read_notification_settings(user: CurrentUser, session: SessionDep) -> NotificationSettings:
    return notification_email.read_settings(session, user)


@me_router.put(
    "/notification-settings/email",
    response_model=NotificationSettings,
    summary="알림용 이메일 등록·변경 (API-012)",
    responses=error_responses("validation_error", "too_many_requests", access="USER", writes=True),
)
def save_notification_email(
    body: NotificationEmailUpdate, user: CurrentUser, session: SessionDep
) -> NotificationSettings:
    return notification_email.save_email(session, user, body.email)


@me_router.patch(
    "/notification-settings",
    response_model=NotificationSettings,
    summary="알림 설정 변경 (API-013)",
    responses=error_responses("validation_error", "invalid_status", access="USER", writes=True),
)
def update_notification_settings(
    body: NotificationSettingsUpdate, user: CurrentUser, session: SessionDep
) -> NotificationSettings:
    return notification_email.set_enabled(session, user, body.email_enabled)


@verification_router.post(
    "",
    status_code=204,
    summary="알림용 이메일 수신 확인 (API-014)",
    responses=error_responses("validation_error", "invalid_token", access="PUBLIC"),
)
def verify_notification_email(body: EmailVerificationToken, session: SessionDep) -> None:
    """메일 링크로 열린 화면이 부른다. 로그인하지 않은 기기에서도 되고 로그인시키지 않는다."""
    notification_email.verify(session, body.token)
