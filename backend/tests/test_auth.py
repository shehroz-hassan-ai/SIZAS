import asyncio
import logging
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from time import time
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.dependencies import auth as auth_dependencies
from app.api.routes import auth as auth_routes
from app.core.config import Settings
from app.db.session import get_db
from app.main import app, create_app, validate_google_oauth_configuration
from app.models import AuthSession, Base, OAuthTransaction, User


@pytest.fixture
def auth_environment(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, sessionmaker[Session], Settings]]:
    database_path = tmp_path / "auth-tests.sqlite"
    engine = create_engine(
        f"sqlite:///{database_path}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    test_session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    settings = Settings(
        app_env="development",
        database_url="postgresql+psycopg://localhost/sizas_test",
        frontend_origin="http://localhost:3000",
        google_client_id="test-client-id",
        google_client_secret="test-client-secret",
        google_redirect_uri="http://localhost:3000/api/auth/google/callback",
    )
    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_dependencies, "get_settings", lambda: settings)

    def override_get_db() -> Iterator[Session]:
        db = test_session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, test_session_factory, settings
    app.dependency_overrides.clear()
    engine.dispose()


def begin_login(client: TestClient) -> tuple[str, dict[str, list[str]]]:
    response = client.get("/api/v1/auth/google/login", follow_redirects=False)
    assert response.status_code == 302
    authorization = urlparse(response.headers["location"])
    return client.cookies.get(auth_dependencies.oauth_state_cookie_name()), parse_qs(
        authorization.query
    )


async def fake_exchange(
    _code: str,
    _verifier: str,
    _redirect_uri: str | None = None,
) -> str:
    return "verified-by-test"


def test_google_login_uses_state_nonce_and_pkce_and_sets_http_only_cookie(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
) -> None:
    client, session_factory, _ = auth_environment

    state_cookie, authorization = begin_login(client)

    assert authorization["client_id"] == ["test-client-id"]
    assert authorization["redirect_uri"] == [
        "http://localhost:3000/api/auth/google/callback"
    ]
    assert authorization["response_type"] == ["code"]
    assert authorization["scope"] == ["openid email profile"]
    assert authorization["state"] == [state_cookie]
    assert authorization["code_challenge_method"] == ["S256"]
    assert len(authorization["code_challenge"][0]) == 43

    cookie = next(
        value
        for value in client.cookies.jar
        if value.name == auth_dependencies.oauth_state_cookie_name()
    )
    assert cookie.has_nonstandard_attr("HttpOnly")
    assert cookie.get_nonstandard_attr("SameSite") == "lax"

    with session_factory() as db:
        transaction = db.scalar(select(OAuthTransaction))
        assert transaction is not None
        assert transaction.state_hash == auth_dependencies.hash_token(state_cookie)
        assert transaction.nonce == ""
        assert transaction.code_verifier == ""
        assert transaction.nonce_encrypted != authorization["nonce"][0]
        assert auth_routes._decrypt_oauth_value(transaction.nonce_encrypted, "") == (
            authorization["nonce"][0]
        )
        assert auth_routes._decrypt_oauth_value(
            transaction.code_verifier_encrypted,
            "",
        )


def test_token_exchange_logs_safe_provider_error_code(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FailedGoogleClient:
        async def __aenter__(self) -> "FailedGoogleClient":
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def post(self, *_args: object, **_kwargs: object):
            return auth_routes.httpx.Response(
                400,
                json={
                    "error": "invalid_grant",
                    "error_description": "sensitive provider response",
                },
                request=auth_routes.httpx.Request(
                    "POST",
                    auth_routes.GOOGLE_TOKEN_ENDPOINT,
                ),
            )

    monkeypatch.setattr(
        auth_routes.httpx,
        "AsyncClient",
        lambda **_kwargs: FailedGoogleClient(),
    )
    caplog.set_level(logging.WARNING, logger="app.api.routes.auth")

    with pytest.raises(auth_routes.GoogleTokenExchangeError):
        asyncio.run(auth_routes.exchange_authorization_code("code", "verifier"))

    assert "http_status=400" in caplog.text
    assert "provider_error=invalid_grant" in caplog.text
    assert "sensitive provider response" not in caplog.text


def test_token_exchange_failure_returns_safe_callback_diagnostic(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, _ = auth_environment
    state, _authorization = begin_login(client)

    async def reject_exchange(
        _code: str,
        _verifier: str,
        _redirect_uri: str | None = None,
    ) -> str:
        raise auth_routes.GoogleTokenExchangeError("token_exchange_invalid_grant")

    monkeypatch.setattr(auth_routes, "exchange_authorization_code", reject_exchange)

    response = client.get(
        "/api/v1/auth/google/callback",
        headers={
            "x-sizas-google-oauth-code": "authorization-code",
            "x-sizas-google-oauth-state": state,
        },
        follow_redirects=False,
    )

    assert response.status_code == 502
    assert response.headers["x-sizas-auth-error"] == "token_exchange_invalid_grant"
    assert response.json() == {
        "detail": "Google could not complete sign-in. Please try again."
    }


def test_protected_identity_endpoint_requires_session_and_uses_google_sub(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, settings = auth_environment
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/dashboard/summary").status_code == 401
    assert client.get("/api/v1/projects").status_code == 401
    state, authorization = begin_login(client)
    monkeypatch.setattr(auth_routes, "exchange_authorization_code", fake_exchange)
    monkeypatch.setattr(
        auth_routes,
        "verify_google_id_token",
        lambda _token, nonce: {
            "iss": "https://accounts.google.com",
            "aud": settings.google_client_id,
            "exp": time() + 300,
            "nonce": nonce,
            "sub": "stable-google-subject",
            "email": "person@example.com",
            "email_verified": True,
            "name": "SIZAS User",
            "picture": "https://example.com/profile.png",
        },
    )

    response = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == settings.frontend_origin
    session_cookie = next(
        value
        for value in client.cookies.jar
        if value.name == auth_dependencies.session_cookie_name()
    )
    assert session_cookie.has_nonstandard_attr("HttpOnly")
    assert session_cookie.get_nonstandard_attr("SameSite") == "lax"
    assert not session_cookie.secure

    current_user = client.get("/api/v1/auth/me", params={"user_id": "forged-id"})
    assert current_user.status_code == 200
    current_user_data = current_user.json()
    assert current_user_data == {
        "id": current_user_data["id"],
        "email": "person@example.com",
        "full_name": "SIZAS User",
        "profile_image": "https://example.com/profile.png",
        "role": "user",
    }
    assert current_user_data["id"] != "forged-id"

    with session_factory() as db:
        users = db.scalars(select(User)).all()
        assert len(users) == 1
        assert users[0].google_sub == "stable-google-subject"
        assert current_user_data["id"] == users[0].id
        assert db.scalar(select(AuthSession)) is not None


def test_existing_google_subject_reuses_user_and_creates_a_fresh_session(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, settings = auth_environment
    monkeypatch.setattr(auth_routes, "exchange_authorization_code", fake_exchange)

    for email, name in (
        ("first@example.com", "First Name"),
        ("updated@example.com", "Updated Name"),
    ):
        state, _authorization = begin_login(client)
        monkeypatch.setattr(
            auth_routes,
            "verify_google_id_token",
            lambda _token, nonce, email=email, name=name: {
                "iss": "https://accounts.google.com",
                "aud": settings.google_client_id,
                "exp": time() + 300,
                "nonce": nonce,
                "sub": "repeat-google-subject",
                "email": email,
                "email_verified": True,
                "name": name,
            },
        )
        response = client.get(
            "/api/v1/auth/google/callback",
            params={"code": "authorization-code", "state": state},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert client.get("/api/v1/auth/me").json()["email"] == email

    with session_factory() as db:
        users = db.scalars(
            select(User).where(User.google_sub == "repeat-google-subject")
        ).all()
        assert len(users) == 1
        assert users[0].email == "updated@example.com"
        assert users[0].full_name == "Updated Name"
        assert len(db.scalars(select(AuthSession)).all()) == 2


def test_oauth_transaction_cannot_be_reused_after_callback(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, settings = auth_environment
    state, _authorization = begin_login(client)
    monkeypatch.setattr(auth_routes, "exchange_authorization_code", fake_exchange)
    monkeypatch.setattr(
        auth_routes,
        "verify_google_id_token",
        lambda _token, nonce: {
            "iss": "https://accounts.google.com",
            "aud": settings.google_client_id,
            "exp": time() + 300,
            "nonce": nonce,
            "sub": "single-use-state-subject",
            "email": "state@example.com",
            "email_verified": True,
        },
    )

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303

    client.cookies.set(auth_dependencies.oauth_state_cookie_name(), state)
    replay = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        follow_redirects=False,
    )
    assert replay.status_code == 400
    with session_factory() as db:
        assert len(db.scalars(select(User)).all()) == 1
        assert len(db.scalars(select(AuthSession)).all()) == 1
        assert db.scalar(select(OAuthTransaction)) is None


def test_expired_session_cannot_access_authenticated_endpoints(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
) -> None:
    client, session_factory, _settings = auth_environment
    session_token = "expired-session-token"
    with session_factory() as db:
        user = User(google_sub="expired-session-subject", email="expired@example.com")
        db.add(user)
        db.flush()
        db.add(
            AuthSession(
                user_id=user.id,
                token_hash=auth_dependencies.hash_token(session_token),
                csrf_token_hash=auth_dependencies.hash_token("expired-csrf-token"),
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            )
        )
        db.commit()
    client.cookies.set(auth_dependencies.session_cookie_name(), session_token)

    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/dashboard/summary").status_code == 401


def test_configured_google_subject_receives_admin_role_on_login(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _session_factory, settings = auth_environment
    settings.admin_google_subs = "another-sub, stable-admin-sub"
    state, _authorization = begin_login(client)
    monkeypatch.setattr(auth_routes, "exchange_authorization_code", fake_exchange)
    monkeypatch.setattr(
        auth_routes,
        "verify_google_id_token",
        lambda _token, nonce: {
            "iss": "https://accounts.google.com",
            "aud": settings.google_client_id,
            "exp": time() + 300,
            "nonce": nonce,
            "sub": "stable-admin-sub",
            "email": "admin@example.com",
            "email_verified": True,
            "name": "SIZAS Admin",
        },
    )

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303
    assert client.get("/api/v1/auth/me").json()["role"] == "admin"


def test_google_id_token_claims_are_checked(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, _, settings = auth_environment
    claims = {
        "iss": "https://accounts.google.com",
        "aud": settings.google_client_id,
        "exp": time() + 300,
        "nonce": "expected-nonce",
        "sub": "google-subject",
        "email": "person@example.com",
        "email_verified": True,
    }

    def fake_verify(
        encoded_token: str,
        _request: object,
        audience: str | None,
        clock_skew_in_seconds: int,
    ) -> dict[str, object]:
        assert encoded_token == "opaque-token"
        assert audience is None
        assert clock_skew_in_seconds == 10
        return claims

    monkeypatch.setattr(auth_routes.id_token, "verify_oauth2_token", fake_verify)

    settings.google_client_ids = " secondary-client-id "
    claims["aud"] = ["secondary-client-id", "another-client"]
    assert (
        auth_routes.verify_google_id_token("opaque-token", "expected-nonce")["sub"]
        == "google-subject"
    )
    claims["aud"] = settings.google_client_id
    claims["exp"] = time() - 5
    assert (
        auth_routes.verify_google_id_token("opaque-token", "expected-nonce")["sub"]
        == "google-subject"
    )
    claims["exp"] = time() + 300

    for field, invalid_value in (
        ("iss", "https://evil.example"),
        ("aud", "another-client"),
        ("exp", time() - 11),
        ("nonce", "another-nonce"),
        ("email_verified", False),
    ):
        claims[field] = invalid_value
        with pytest.raises(auth_routes.InvalidGoogleToken) as error:
            auth_routes.verify_google_id_token("opaque-token", "expected-nonce")
        expected_reason = {
            "iss": "issuer",
            "aud": "audience",
            "exp": "expiration",
            "nonce": "nonce",
            "email_verified": "email_unverified",
        }[field]
        assert error.value.reason == expected_reason
        claims[field] = {
            "iss": "https://accounts.google.com",
            "aud": settings.google_client_id,
            "exp": time() + 300,
            "nonce": "expected-nonce",
            "email_verified": True,
        }[field]


def test_google_token_verification_logs_reason_without_exception_details(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    def reject_token(
        _token: str,
        _request: object,
        **_kwargs: object,
    ) -> dict[str, object]:
        raise ValueError("Token has wrong audience private-client-value")

    monkeypatch.setattr(auth_routes.id_token, "verify_oauth2_token", reject_token)
    caplog.set_level(logging.WARNING, logger="app.api.routes.auth")

    with pytest.raises(auth_routes.InvalidGoogleToken) as error:
        auth_routes.verify_google_id_token("opaque-token", "expected-nonce")

    assert error.value.reason == "audience"
    assert "reason=audience" in caplog.text
    assert "private-client-value" not in caplog.text


@pytest.mark.parametrize(
    ("exception", "expected_reason"),
    [
        (ValueError("Token has wrong audience"), "audience"),
        (ValueError("Token expired"), "expiration"),
        (ValueError("Token used too early; check clock"), "clock_skew"),
        (auth_routes.GoogleAuthError("Wrong issuer"), "issuer"),
        (auth_routes.TransportError("certificate endpoint unreachable"), "certificate_fetch"),
        (auth_routes.MalformedError("Could not verify token signature."), "signature"),
    ],
)
def test_google_token_verification_classifies_internal_errors(
    exception: Exception,
    expected_reason: str,
) -> None:
    assert (
        auth_routes._google_token_verification_reason(exception)
        == expected_reason
    )


def test_google_auth_environment_values_are_normalized() -> None:
    settings = Settings(
        google_client_id=' "primary-client" ',
        google_client_ids='"secondary-client", \'third-client\'',
        google_client_secret=' "secret-value" ',
        allowed_origins='"https://studio.example", "https://*.vercel.app"',
    )

    assert settings.google_client_id == "primary-client"
    assert settings.google_client_ids == '"secondary-client", \'third-client\''
    assert settings.google_client_secret == "secret-value"
    assert settings.google_oauth_client_ids == (
        "primary-client",
        "secondary-client",
        "third-client",
    )
    assert settings.is_origin_allowed("https://sizas-preview.vercel.app")
    assert not settings.is_origin_allowed("https://attacker.example")


def test_google_auth_startup_requires_client_id() -> None:
    settings = Settings(google_client_id="", google_client_secret="test-secret")

    with pytest.raises(RuntimeError, match="GOOGLE_CLIENT_ID"):
        validate_google_oauth_configuration(settings)


def test_google_auth_startup_logs_only_client_id_prefix(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settings = Settings(
        google_client_id="public-client-id.apps.googleusercontent.com",
        google_client_secret="secret-that-must-not-be-logged",
        allowed_origins="http://localhost:3000",
    )
    caplog.set_level(logging.INFO, logger="app.main")

    validate_google_oauth_configuration(settings)

    assert "client_id_prefix=public" in caplog.text
    assert "secret-that-must-not-be-logged" not in caplog.text


def test_google_auth_config_check_exposes_only_booleans(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
) -> None:
    client, _, settings = auth_environment
    settings.allowed_origins = "https://*.vercel.app"

    response = client.get("/api/v1/auth/config-check")

    assert response.status_code == 200
    assert response.json() == {
        "client_id_set": True,
        "origins_configured": True,
    }


def test_google_oauth_uses_allowed_preview_origin_for_both_steps(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, settings = auth_environment
    settings.allowed_origins = "https://*.vercel.app"
    preview_origin = "https://sizas-feature.vercel.app"
    login = client.get(
        "/api/v1/auth/google/login",
        headers={"x-sizas-oauth-origin": preview_origin},
        follow_redirects=False,
    )
    authorization = parse_qs(urlparse(login.headers["location"]).query)
    state = authorization["state"][0]
    callback_uri = f"{preview_origin}/api/auth/google/callback"
    exchanged_redirects: list[str] = []

    async def fake_exchange_for_preview(
        _code: str,
        _verifier: str,
        redirect_uri: str,
    ) -> str:
        exchanged_redirects.append(redirect_uri)
        return "verified-by-test"

    monkeypatch.setattr(
        auth_routes,
        "exchange_authorization_code",
        fake_exchange_for_preview,
    )
    monkeypatch.setattr(
        auth_routes,
        "verify_google_id_token",
        lambda _token, nonce: {
            "iss": "https://accounts.google.com",
            "aud": settings.google_client_id,
            "exp": time() + 300,
            "nonce": nonce,
            "sub": "preview-subject",
            "email": "preview@example.com",
            "email_verified": True,
        },
    )

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        headers={"x-sizas-oauth-origin": preview_origin},
        follow_redirects=False,
    )

    assert login.status_code == 302
    assert authorization["redirect_uri"] == [callback_uri]
    assert callback.status_code == 303
    assert callback.headers["location"] == f"{preview_origin}/dashboard"
    assert exchanged_redirects == [callback_uri]


def test_oauth_callback_rejects_bad_state_without_creating_a_session(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
) -> None:
    client, session_factory, _ = auth_environment
    begin_login(client)

    response = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": "forged-state"},
        follow_redirects=False,
    )

    assert response.status_code == 400
    assert response.json() == {"detail": "OAuth state is invalid or expired."}
    assert "sizas_oauth_state" in response.headers["set-cookie"]
    with session_factory() as db:
        assert db.scalar(select(User)) is None
        assert db.scalar(select(AuthSession)) is None


def test_oauth_callback_rejects_unverified_google_identity(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, _ = auth_environment
    state, _authorization = begin_login(client)
    monkeypatch.setattr(auth_routes, "exchange_authorization_code", fake_exchange)

    def reject_token(_token: str, _nonce: str) -> dict[str, object]:
        raise auth_routes.InvalidGoogleToken

    monkeypatch.setattr(auth_routes, "verify_google_id_token", reject_token)
    response = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        follow_redirects=False,
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Google identity could not be verified."}
    with session_factory() as db:
        assert db.scalar(select(User)) is None
        assert db.scalar(select(AuthSession)) is None


def test_logout_requires_csrf_origin_and_revokes_session(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, session_factory, settings = auth_environment
    state, _authorization = begin_login(client)
    monkeypatch.setattr(auth_routes, "exchange_authorization_code", fake_exchange)
    monkeypatch.setattr(
        auth_routes,
        "verify_google_id_token",
        lambda _token, nonce: {
            "iss": "https://accounts.google.com",
            "aud": settings.google_client_id,
            "exp": time() + 300,
            "nonce": nonce,
            "sub": "logout-test-subject",
            "email": "logout@example.com",
            "email_verified": True,
        },
    )
    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        follow_redirects=False,
    )
    assert callback.status_code == 303

    csrf_response = client.get("/api/v1/auth/csrf")
    assert csrf_response.status_code == 200
    csrf_token = csrf_response.json()["csrf_token"]

    missing_token = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": settings.frontend_origin},
    )
    assert missing_token.status_code == 403
    invalid_token = client.post(
        "/api/v1/auth/logout",
        headers={
            "Origin": settings.frontend_origin,
            "X-CSRF-Token": "invalid-csrf-token",
        },
    )
    assert invalid_token.status_code == 403
    bad_origin = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "https://attacker.example", "X-CSRF-Token": csrf_token},
    )
    assert bad_origin.status_code == 403

    logout_response = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": settings.frontend_origin, "X-CSRF-Token": csrf_token},
    )
    assert logout_response.status_code == 200
    assert logout_response.json() == {"status": "ok"}
    assert client.get("/api/v1/auth/me").status_code == 401
    with session_factory() as db:
        auth_session = db.scalar(select(AuthSession))
        assert auth_session is not None
        assert auth_session.revoked_at is not None


@pytest.mark.parametrize("missing_credential", ["google_client_id", "google_client_secret"])
def test_google_login_is_disabled_without_real_credentials(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    missing_credential: str,
) -> None:
    client, _, settings = auth_environment
    setattr(settings, missing_credential, "")

    response = client.get("/api/v1/auth/google/login")

    assert response.status_code == 503
    assert response.json() == {"detail": "Google authentication is not configured."}


def test_production_oauth_state_cookie_is_secure_and_host_only(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
) -> None:
    client, _, settings = auth_environment
    settings.app_env = "production"

    response = client.get("/api/v1/auth/google/login", follow_redirects=False)

    assert response.status_code == 302
    assert "__Host-sizas_oauth_state=" in response.headers["set-cookie"]
    assert "secure" in response.headers["set-cookie"].lower()
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=lax" in response.headers["set-cookie"].lower()


def test_production_session_cookie_is_secure_http_only_and_host_only(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _, settings = auth_environment
    settings.app_env = "production"
    login = client.get("/api/v1/auth/google/login", follow_redirects=False)
    assert login.status_code == 302
    state = parse_qs(urlparse(login.headers["location"]).query)["state"][0]
    monkeypatch.setattr(auth_routes, "exchange_authorization_code", fake_exchange)
    monkeypatch.setattr(
        auth_routes,
        "verify_google_id_token",
        lambda _token, nonce: {
            "iss": "https://accounts.google.com",
            "aud": settings.google_client_id,
            "exp": time() + 300,
            "nonce": nonce,
            "sub": "secure-cookie-subject",
            "email": "secure@example.com",
            "email_verified": True,
        },
    )

    callback = client.get(
        "/api/v1/auth/google/callback",
        params={"code": "authorization-code", "state": state},
        headers={
            "Cookie": f"{auth_dependencies.oauth_state_cookie_name()}={state}",
        },
        follow_redirects=False,
    )

    assert callback.status_code == 303
    session_cookie = next(
        value
        for value in callback.headers.get_list("set-cookie")
        if value.startswith("__Host-sizas_session=")
    )
    assert "secure" in session_cookie.lower()
    assert "httponly" in session_cookie.lower()
    assert "samesite=lax" in session_cookie.lower()
    assert "path=/" in session_cookie.lower()
    assert "domain=" not in session_cookie.lower()


def test_cors_allows_only_the_configured_frontend_origin(
    auth_environment: tuple[TestClient, sessionmaker[Session], Settings],
) -> None:
    client, _, settings = auth_environment

    allowed = client.options(
        "/api/v1/auth/logout",
        headers={
            "Origin": settings.frontend_origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )
    rejected = client.options(
        "/api/v1/auth/logout",
        headers={
            "Origin": "https://attacker.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-csrf-token",
        },
    )

    assert allowed.headers["access-control-allow-origin"] == settings.frontend_origin
    assert "access-control-allow-origin" not in rejected.headers


def test_cors_allows_origins_from_configured_preview_pattern(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        database_url=None,
        google_client_id="test-client",
        google_client_secret="test-secret",
        allowed_origins="http://localhost:3000,https://*.vercel.app",
    )
    monkeypatch.setattr("app.main.get_settings", lambda: settings)
    test_app = create_app()

    with TestClient(test_app) as client:
        allowed = client.options(
            "/api/v1/auth/logout",
            headers={
                "Origin": "https://sizas-preview.vercel.app",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-csrf-token",
            },
        )
        rejected = client.options(
            "/api/v1/auth/logout",
            headers={
                "Origin": "https://attacker.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-csrf-token",
            },
        )

    assert (
        allowed.headers["access-control-allow-origin"]
        == "https://sizas-preview.vercel.app"
    )
    assert "access-control-allow-origin" not in rejected.headers
