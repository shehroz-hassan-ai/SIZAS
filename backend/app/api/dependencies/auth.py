import hashlib
import hmac
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import get_db
from app.models import AuthSession, User


@dataclass(frozen=True)
class AuthenticatedIdentity:
    user: User
    session: AuthSession


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def session_cookie_name() -> str:
    if get_settings().secure_cookies:
        return "__Host-sizas_session"
    return "sizas_session"


def oauth_state_cookie_name() -> str:
    if get_settings().secure_cookies:
        return "__Host-sizas_oauth_state"
    return "sizas_oauth_state"


def get_authenticated_identity(
    request: Request,
    db: Session = Depends(get_db),
) -> AuthenticatedIdentity:
    token = request.cookies.get(session_cookie_name())
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    record = db.execute(
        select(AuthSession, User)
        .join(User, User.id == AuthSession.user_id)
        .where(
            AuthSession.token_hash == hash_token(token),
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(timezone.utc),
        )
    ).one_or_none()
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is invalid or expired.",
        )

    auth_session, user = record
    return AuthenticatedIdentity(user=user, session=auth_session)


def get_current_user(
    identity: AuthenticatedIdentity = Depends(get_authenticated_identity),
) -> User:
    return identity.user


def require_admin(
    user: User = Depends(get_current_user),
) -> User:
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator access required.",
        )
    return user


def require_csrf(
    request: Request,
    identity: AuthenticatedIdentity = Depends(get_authenticated_identity),
) -> AuthenticatedIdentity:
    settings = get_settings()
    origin = request.headers.get("origin")
    if not settings.is_origin_allowed(origin):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Request origin is not allowed.",
        )

    csrf_token = request.headers.get("x-csrf-token")
    if not csrf_token or not hmac.compare_digest(
        hash_token(csrf_token),
        identity.session.csrf_token_hash,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="CSRF token is missing or invalid.",
        )
    return identity
