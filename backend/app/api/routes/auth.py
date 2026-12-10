import base64
import hashlib
import hmac
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse
from google.auth.exceptions import (
    GoogleAuthError,
    MalformedError,
    TransportError,
)
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from pydantic import BaseModel
from requests.exceptions import RequestException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.dependencies.auth import (
    AuthenticatedIdentity,
    get_authenticated_identity,
    get_current_user,
    hash_token,
    oauth_state_cookie_name,
    require_csrf,
    session_cookie_name,
)
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models import AuthSession, OAuthTransaction, User

router = APIRouter(prefix="/auth")
logger = logging.getLogger(__name__)
GOOGLE_AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"https://accounts.google.com", "accounts.google.com"}
GOOGLE_CLOCK_SKEW_SECONDS = 10
GOOGLE_CALLBACK_PATH = "/api/auth/google/callback"
GOOGLE_ERROR_CODES = {
    "admin_policy_enforced",
    "access_denied",
    "account_selection_required",
    "consent_required",
    "disallowed_useragent",
    "interaction_required",
    "invalid_client",
    "invalid_grant",
    "invalid_request",
    "invalid_scope",
    "login_required",
    "org_internal",
    "redirect_uri_mismatch",
    "server_error",
    "temporarily_unavailable",
    "unauthorized_client",
    "unsupported_grant_type",
    "unsupported_response_type",
}


class UserResponse(BaseModel):
    id: str
    email: str
    full_name: str | None
    profile_image: str | None
    role: str


class CsrfResponse(BaseModel):
    csrf_token: str


class InvalidGoogleToken(Exception):
    def __init__(self, reason: str = "invalid_claims") -> None:
        super().__init__(reason)
        self.reason = reason


class GoogleTokenExchangeError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _safe_google_error_code(value: object) -> str:
    if isinstance(value, str) and value in GOOGLE_ERROR_CODES:
        return value
    return "unknown"


def _oauth_redirect_uri(request: Request, settings: Settings) -> str:
    origin = request.headers.get("x-sizas-oauth-origin")
    if not origin:
        return settings.google_redirect_uri
    if not settings.is_origin_allowed(origin):
        raise ValueError("OAuth origin is not allowed")
    return f"{origin.rstrip('/')}{GOOGLE_CALLBACK_PATH}"


def _google_token_verification_reason(exc: Exception) -> str:
    if isinstance(exc, (RequestException, TransportError)):
        return "certificate_fetch"

    message = str(exc).casefold()
    if "wrong issuer" in message:
        return "issuer"
    if "audience" in message:
        return "audience"
    if "used too early" in message or "clock" in message:
        return "clock_skew"
    if "expired" in message:
        return "expiration"
    if isinstance(exc, MalformedError) or "signature" in message:
        return "signature"
    return "token_verification"


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _oauth_transaction_cipher() -> Fernet:
    secret = get_settings().google_client_secret
    key = hmac.new(
        secret.encode("utf-8"),
        b"sizas-google-oauth-transaction-v1",
        hashlib.sha256,
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _encrypt_oauth_value(value: str) -> str:
    return _oauth_transaction_cipher().encrypt(value.encode("utf-8")).decode("ascii")


def _decrypt_oauth_value(encrypted: str | None, legacy: str) -> str:
    if encrypted is None:
        return legacy
    try:
        return _oauth_transaction_cipher().decrypt(encrypted.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeDecodeError, ValueError) as exc:
        raise InvalidToken from exc


def _set_state_cookie(response: Response, state: str) -> None:
    settings = get_settings()
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        key=oauth_state_cookie_name(),
        value=state,
        max_age=settings.oauth_state_ttl_seconds,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


def _delete_state_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        key=oauth_state_cookie_name(),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


@router.get("/google/login", include_in_schema=False)
def google_login(request: Request, db: Session = Depends(get_db)) -> Response:
    settings = get_settings()
    if not settings.google_client_id or not settings.google_client_secret:
        logger.error("Google OAuth is unavailable because required settings are missing.")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google authentication is not configured.",
        )
    try:
        redirect_uri = _oauth_redirect_uri(request, settings)
    except ValueError as exc:
        logger.warning("Google OAuth login rejected an unconfigured origin.")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Google sign-in origin is not configured.",
        ) from exc

    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(64)
    code_challenge = _b64url(hashlib.sha256(code_verifier.encode("ascii")).digest())
    db.execute(
        delete(OAuthTransaction).where(
            OAuthTransaction.expires_at <= datetime.now(timezone.utc)
        )
    )
    db.add(
        OAuthTransaction(
            state_hash=hash_token(state),
            nonce="",
            code_verifier="",
            nonce_encrypted=_encrypt_oauth_value(nonce),
            code_verifier_encrypted=_encrypt_oauth_value(code_verifier),
            expires_at=datetime.now(timezone.utc)
            + timedelta(seconds=settings.oauth_state_ttl_seconds),
        )
    )
    db.commit()

    authorization_url = f"{GOOGLE_AUTHORIZATION_ENDPOINT}?{urlencode({
        'client_id': settings.google_client_id,
        'redirect_uri': redirect_uri,
        'response_type': 'code',
        'scope': 'openid email profile',
        'state': state,
        'nonce': nonce,
        'code_challenge': code_challenge,
        'code_challenge_method': 'S256',
    })}"
    response = RedirectResponse(authorization_url, status_code=status.HTTP_302_FOUND)
    _set_state_cookie(response, state)
    return response


async def exchange_authorization_code(
    code: str,
    code_verifier: str,
    redirect_uri: str | None = None,
) -> str:
    settings = get_settings()
    redirect_uri = redirect_uri or settings.google_redirect_uri
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                GOOGLE_TOKEN_ENDPOINT,
                data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                    "code_verifier": code_verifier,
                },
            )
    except httpx.RequestError as exc:
        logger.warning(
            "Google OAuth token request failed (transport_error=%s).",
            type(exc).__name__,
        )
        raise GoogleTokenExchangeError("token_exchange_transport_error") from exc

    if response.is_error:
        try:
            response_body = response.json()
        except ValueError:
            response_body = None
        provider_error = (
            response_body.get("error")
            if isinstance(response_body, dict)
            else None
        )
        logger.warning(
            "Google OAuth token exchange was rejected "
            "(http_status=%s, provider_error=%s).",
            response.status_code,
            _safe_google_error_code(provider_error),
        )
        raise GoogleTokenExchangeError(
            f"token_exchange_{_safe_google_error_code(provider_error)}"
        )
    try:
        response_body = response.json()
    except ValueError as exc:
        logger.warning("Google OAuth token endpoint returned invalid JSON.")
        raise GoogleTokenExchangeError("token_response_invalid_json") from exc
    id_token_value = (
        response_body.get("id_token") if isinstance(response_body, dict) else None
    )
    if not isinstance(id_token_value, str) or not id_token_value:
        logger.warning("Google OAuth token response did not contain an ID token.")
        raise GoogleTokenExchangeError("token_response_missing_id_token")
    return id_token_value


def verify_google_id_token(
    encoded_token: str,
    expected_nonce: str,
) -> dict[str, Any]:
    settings = get_settings()
    try:
        # Validate audiences below so both scalar and multi-audience ID tokens work.
        claims = id_token.verify_oauth2_token(
            encoded_token,
            GoogleRequest(),
            audience=None,
            clock_skew_in_seconds=GOOGLE_CLOCK_SKEW_SECONDS,
        )
    except (GoogleAuthError, RequestException, ValueError) as exc:
        reason = _google_token_verification_reason(exc)
        logger.warning("ID token verification failed (reason=%s).", reason)
        raise InvalidGoogleToken(reason) from exc

    issuer = claims.get("iss")
    audience = claims.get("aud")
    expires_at = claims.get("exp")
    nonce = claims.get("nonce")
    valid_audience = (
        audience in settings.google_oauth_client_ids
        if isinstance(audience, str)
        else isinstance(audience, list)
        and any(
            isinstance(client_id, str)
            and client_id in settings.google_oauth_client_ids
            for client_id in audience
        )
    )
    if issuer not in GOOGLE_ISSUERS:
        raise InvalidGoogleToken("issuer")
    if not valid_audience:
        raise InvalidGoogleToken("audience")
    if (
        not isinstance(expires_at, (int, float))
        or expires_at + GOOGLE_CLOCK_SKEW_SECONDS <= time.time()
    ):
        raise InvalidGoogleToken("expiration")
    if not isinstance(nonce, str) or not secrets.compare_digest(nonce, expected_nonce):
        raise InvalidGoogleToken("nonce")
    if claims.get("email_verified") is not True:
        raise InvalidGoogleToken("email_unverified")
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise InvalidGoogleToken("subject")
    if not isinstance(claims.get("email"), str) or not claims["email"]:
        raise InvalidGoogleToken("email")
    if len(claims["email"]) > 320 or len(claims["sub"]) > 255:
        raise InvalidGoogleToken("claim_length")
    for optional_field, max_length in (("name", 255), ("picture", 2048)):
        value = claims.get(optional_field)
        if value is not None and (not isinstance(value, str) or len(value) > max_length):
            raise InvalidGoogleToken("optional_claim")
    return claims


@router.get("/config-check", include_in_schema=False)
def google_auth_config_check() -> dict[str, bool]:
    settings = get_settings()
    return {
        "client_id_set": bool(settings.google_client_id),
        "origins_configured": settings.origins_configured,
    }


def _callback_error(
    detail: str,
    status_code: int,
    error_code: str,
) -> JSONResponse:
    response = JSONResponse({"detail": detail}, status_code=status_code)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-SIZAS-Auth-Error"] = error_code
    _delete_state_cookie(response)
    return response


@router.get("/google/callback", include_in_schema=False)
async def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
) -> Response:
    settings = get_settings()
    code = code or request.headers.get("x-sizas-google-oauth-code")
    state = state or request.headers.get("x-sizas-google-oauth-state")
    error = error or request.headers.get("x-sizas-google-oauth-error")
    if not settings.google_client_id or not settings.google_client_secret:
        logger.error("Google OAuth is unavailable because required settings are missing.")
        return _callback_error(
            "Google authentication is not configured.",
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "oauth_not_configured",
        )
    try:
        redirect_uri = _oauth_redirect_uri(request, settings)
    except ValueError:
        logger.warning("Google OAuth callback rejected an unconfigured origin.")
        return _callback_error(
            "Google sign-in origin is not configured.",
            status.HTTP_403_FORBIDDEN,
            "oauth_origin_not_allowed",
        )
    if error:
        logger.warning(
            "Google OAuth authorization was rejected by the provider "
            "(provider_error=%s).",
            _safe_google_error_code(error),
        )
        return _callback_error(
            "Google sign-in was cancelled or denied.",
            status.HTTP_400_BAD_REQUEST,
            f"provider_{_safe_google_error_code(error)}",
        )

    cookie_state = request.cookies.get(oauth_state_cookie_name())
    if (
        not state
        or not cookie_state
        or not secrets.compare_digest(state, cookie_state)
    ):
        logger.warning("Google OAuth callback state cookie did not match.")
        return _callback_error(
            "OAuth state is invalid or expired.",
            status.HTTP_400_BAD_REQUEST,
            "state_cookie_mismatch",
        )

    transaction = db.scalar(
        select(OAuthTransaction).where(
            OAuthTransaction.state_hash == hash_token(state),
            OAuthTransaction.expires_at > datetime.now(timezone.utc),
        )
    )
    if transaction is None:
        logger.warning("Google OAuth transaction was missing or expired.")
        return _callback_error(
            "OAuth state is invalid or expired.",
            status.HTTP_400_BAD_REQUEST,
            "state_transaction_missing",
        )
    if not code:
        db.delete(transaction)
        db.commit()
        return _callback_error(
            "Google did not return an authorization code.",
            status.HTTP_400_BAD_REQUEST,
            "missing_authorization_code",
        )

    try:
        nonce = _decrypt_oauth_value(transaction.nonce_encrypted, transaction.nonce)
        code_verifier = _decrypt_oauth_value(
            transaction.code_verifier_encrypted,
            transaction.code_verifier,
        )
    except InvalidToken:
        logger.error("Google OAuth transaction secrets could not be decrypted.")
        db.delete(transaction)
        db.commit()
        return _callback_error(
            "OAuth transaction could not be verified. Please sign in again.",
            status.HTTP_400_BAD_REQUEST,
            "oauth_transaction_unreadable",
        )
    db.delete(transaction)
    db.commit()

    try:
        encoded_token = await exchange_authorization_code(
            code,
            code_verifier,
            redirect_uri,
        )
    except GoogleTokenExchangeError as exc:
        return _callback_error(
            "Google could not complete sign-in. Please try again.",
            status.HTTP_502_BAD_GATEWAY,
            exc.reason,
        )
    try:
        claims = await run_in_threadpool(verify_google_id_token, encoded_token, nonce)
    except InvalidGoogleToken as exc:
        logger.warning(
            "Google OAuth ID token failed identity verification (reason=%s).",
            exc.reason,
        )
        return _callback_error(
            "Google identity could not be verified.",
            status.HTTP_401_UNAUTHORIZED,
            f"identity_{exc.reason}",
        )

    now = datetime.now(timezone.utc)
    db.execute(
        delete(AuthSession).where(
            (AuthSession.expires_at <= now) | (AuthSession.revoked_at.is_not(None))
        )
    )
    google_sub = claims["sub"]
    user = db.scalar(select(User).where(User.google_sub == google_sub))
    if user is None:
        user = User(
            google_sub=google_sub,
            email=claims["email"],
            full_name=claims.get("name"),
            profile_image=claims.get("picture"),
            last_login=now,
            role=(
                "admin"
                if google_sub in settings.configured_admin_google_subs
                else "user"
            ),
        )
        db.add(user)
    else:
        user.email = claims["email"]
        user.full_name = claims.get("name")
        user.profile_image = claims.get("picture")
        user.last_login = now
        if google_sub in settings.configured_admin_google_subs:
            user.role = "admin"

    db.flush()
    session_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    auth_session = AuthSession(
        user_id=user.id,
        token_hash=hash_token(session_token),
        csrf_token_hash=hash_token(csrf_token),
        expires_at=now + timedelta(seconds=settings.session_ttl_seconds),
    )
    db.add(auth_session)
    db.commit()

    redirect_parts = urlsplit(redirect_uri)
    oauth_origin = f"{redirect_parts.scheme}://{redirect_parts.netloc}"
    frontend_redirect = (
        f"{oauth_origin}/dashboard"
        if request.headers.get("x-sizas-oauth-origin")
        else settings.frontend_origin
    )
    redirect = RedirectResponse(
        frontend_redirect,
        status_code=status.HTTP_303_SEE_OTHER,
    )
    redirect.headers["Cache-Control"] = "no-store"
    redirect.set_cookie(
        key=session_cookie_name(),
        value=session_token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )
    _delete_state_cookie(redirect)
    return redirect


@router.get("/me", response_model=UserResponse)
def read_current_user(
    response: Response,
    user: User = Depends(get_current_user),
) -> UserResponse:
    response.headers["Cache-Control"] = "no-store"
    return UserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        profile_image=user.profile_image,
        role=user.role,
    )


@router.get("/csrf", response_model=CsrfResponse)
def issue_csrf_token(
    response: Response,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(get_authenticated_identity),
) -> CsrfResponse:
    response.headers["Cache-Control"] = "no-store"
    token = secrets.token_urlsafe(32)
    identity.session.csrf_token_hash = hash_token(token)
    db.commit()
    return CsrfResponse(csrf_token=token)


@router.post("/logout")
def logout(
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> Response:
    identity.session.revoked_at = datetime.now(timezone.utc)
    db.commit()

    response = JSONResponse({"status": "ok"})
    response.headers["Cache-Control"] = "no-store"
    settings = get_settings()
    response.delete_cookie(
        key=session_cookie_name(),
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )
    return response