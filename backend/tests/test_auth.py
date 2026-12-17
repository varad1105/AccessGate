from datetime import datetime, timedelta, timezone
import os

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import jwt
import pytest

from app.auth import (
    AuthenticatedUser,
    create_access_token,
    require_role,
    router as auth_router,
)
from app.config import AUTH_COOKIE_NAME, JWT_ALGORITHM, get_jwt_secret
from app.errors import register_error_handlers
from app.main import app
from app.rate_limit import MAX_FAILED_LOGINS_PER_IP, login_rate_limiter
from app.seed import DEMO_PASSWORD, main as seed_database


@pytest.fixture(scope="module", autouse=True)
def seeded_database() -> None:
    seed_database()


@pytest.fixture(autouse=True)
def reset_rate_limiter() -> None:
    login_rate_limiter.reset()


def _seed_password() -> str:
    return os.environ.get("SEED_PASSWORD", DEMO_PASSWORD)


def _assert_error_shape(payload: dict, expected_code: str) -> None:
    assert set(payload.keys()) == {"code", "message", "details"}
    assert payload["code"] == expected_code
    assert isinstance(payload["message"], str) and payload["message"]


def test_login_sets_cookie_flags_and_omits_password_hash() -> None:
    client = TestClient(app)
    response = client.post(
        "/api/auth/login",
        json={"username": "c1", "password": _seed_password()},
    )

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "id": "c1",
        "username": "c1",
        "role": "consumer",
        "display_name": "Consumer 1",
    }
    assert "password_hash" not in response.text

    set_cookie = response.headers.get("set-cookie", "")
    lower_cookie = set_cookie.lower()
    assert f"{AUTH_COOKIE_NAME}=" in set_cookie
    assert "httponly" in lower_cookie
    assert "samesite=lax" in lower_cookie
    assert "max-age=1800" in lower_cookie
    assert "secure" not in lower_cookie

    token = client.cookies.get(AUTH_COOKIE_NAME)
    assert token
    claims = jwt.decode(token, get_jwt_secret(), algorithms=[JWT_ALGORITHM])
    assert claims["sub"] == "c1"
    assert claims["role"] == "consumer"
    assert claims["exp"] - claims["iat"] == 1800

    me_response = client.get("/api/auth/me")
    assert me_response.status_code == 200
    assert me_response.json() == body
    assert "password_hash" not in me_response.text


def test_login_sets_secure_cookie_flag_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COOKIE_SECURE", "true")
    client = TestClient(app)
    response = client.post(
        "/api/auth/login",
        json={"username": "anna", "password": _seed_password()},
    )

    assert response.status_code == 200
    set_cookie = response.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=lax" in set_cookie
    assert "secure" in set_cookie


def test_logout_clears_cookie_and_rejects_subsequent_me() -> None:
    client = TestClient(app)
    login_response = client.post(
        "/api/auth/login",
        json={"username": "anna", "password": _seed_password()},
    )
    assert login_response.status_code == 200

    logout_response = client.post("/api/auth/logout")
    assert logout_response.status_code == 200
    assert logout_response.json() == {"status": "ok"}

    me_response = client.get("/api/auth/me")
    assert me_response.status_code == 401
    _assert_error_shape(me_response.json(), "UNAUTHENTICATED")


def test_me_missing_token_returns_unauthenticated() -> None:
    client = TestClient(app)
    response = client.get("/api/auth/me")

    assert response.status_code == 401
    _assert_error_shape(response.json(), "UNAUTHENTICATED")


def test_me_expired_token_returns_session_expired() -> None:
    user = AuthenticatedUser(
        id="c1",
        username="c1",
        role="consumer",
        display_name="Consumer 1",
    )
    expired_token = create_access_token(
        user,
        now=datetime.now(timezone.utc) - timedelta(minutes=31),
    )

    client = TestClient(app)
    client.cookies.set(AUTH_COOKIE_NAME, expired_token)
    response = client.get("/api/auth/me")

    assert response.status_code == 401
    _assert_error_shape(response.json(), "SESSION_EXPIRED")


def test_me_invalid_token_returns_unauthenticated() -> None:
    client = TestClient(app)
    client.cookies.set(AUTH_COOKIE_NAME, "not-a-valid-jwt")
    response = client.get("/api/auth/me")

    assert response.status_code == 401
    _assert_error_shape(response.json(), "UNAUTHENTICATED")


def test_error_shape_for_bad_credentials_validation_and_404() -> None:
    client = TestClient(app)

    bad_creds = client.post(
        "/api/auth/login",
        json={"username": "c1", "password": "wrong-password"},
    )
    assert bad_creds.status_code == 401
    _assert_error_shape(bad_creds.json(), "INVALID_CREDENTIALS")

    bad_body = client.post(
        "/api/auth/login",
        json={"username": "c1", "password": 12345},
    )
    assert bad_body.status_code == 422
    _assert_error_shape(bad_body.json(), "VALIDATION_ERROR")
    assert "12345" not in bad_body.text

    not_found = client.get("/api/does-not-exist")
    assert not_found.status_code == 404
    _assert_error_shape(not_found.json(), "NOT_FOUND")


def test_login_rate_limiting_blocks_repeated_failures() -> None:
    client = TestClient(app)

    for _ in range(MAX_FAILED_LOGINS_PER_IP):
        response = client.post(
            "/api/auth/login",
            json={"username": "c1", "password": "wrong-password"},
        )
        assert response.status_code == 401

    throttled = client.post(
        "/api/auth/login",
        json={"username": "c1", "password": _seed_password()},
    )
    assert throttled.status_code == 429
    _assert_error_shape(throttled.json(), "RATE_LIMITED")
    assert "retry-after" in {k.lower() for k in throttled.headers.keys()}


def test_require_role_enforces_roles_and_auth_codes() -> None:
    role_app = FastAPI()
    register_error_handlers(role_app)
    role_app.include_router(auth_router)

    @role_app.get("/api/test/consumer-only")
    def consumer_only(
        user: AuthenticatedUser = Depends(require_role("consumer")),
    ) -> dict[str, str]:
        return {"user_id": user.id}

    @role_app.get("/api/test/owner-only")
    def owner_only(
        user: AuthenticatedUser = Depends(require_role("owner")),
    ) -> dict[str, str]:
        return {"user_id": user.id}

    @role_app.get("/api/test/auditor-only")
    def auditor_only(
        user: AuthenticatedUser = Depends(require_role("auditor")),
    ) -> dict[str, str]:
        return {"user_id": user.id}

    client = TestClient(role_app)

    assert client.get("/api/test/consumer-only").status_code == 401
    assert client.get("/api/test/consumer-only").json()["code"] == "UNAUTHENTICATED"

    expired = create_access_token(
        AuthenticatedUser(id="c1", username="c1", role="consumer", display_name="Consumer 1"),
        now=datetime.now(timezone.utc) - timedelta(minutes=31),
    )
    client.cookies.set(AUTH_COOKIE_NAME, expired)
    expired_res = client.get("/api/test/consumer-only")
    assert expired_res.status_code == 401
    _assert_error_shape(expired_res.json(), "SESSION_EXPIRED")

    client.cookies.clear()
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "c1", "password": _seed_password()},
        ).status_code
        == 200
    )
    assert client.get("/api/test/consumer-only").status_code == 200
    forbidden_res = client.get("/api/test/owner-only")
    assert forbidden_res.status_code == 403
    _assert_error_shape(forbidden_res.json(), "FORBIDDEN")

    assert (
        client.post(
            "/api/auth/login",
            json={"username": "aud", "password": _seed_password()},
        ).status_code
        == 200
    )
    assert client.get("/api/test/auditor-only").status_code == 200
    assert client.get("/api/test/consumer-only").status_code == 403
    assert client.get("/api/test/owner-only").status_code == 403
