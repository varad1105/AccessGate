from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, Depends, Request, Response
import jwt
import psycopg
from pydantic import BaseModel, Field

from app.config import (
    AUTH_COOKIE_NAME,
    JWT_ALGORITHM,
    JWT_EXPIRY_MINUTES,
    get_cookie_secure,
    get_jwt_secret,
)
from app.database import get_db
from app.errors import ApiError
from app.rate_limit import login_rate_limiter

Role = Literal["consumer", "owner", "auditor"]
_password_hasher = PasswordHasher()

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class AuthenticatedUser(BaseModel):
    """Public user representation; never includes password_hash."""

    id: str
    username: str
    role: Role
    display_name: str


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    user: AuthenticatedUser,
    now: datetime | None = None,
    expires_delta: timedelta | None = None,
) -> str:
    issued_at = now or datetime.now(timezone.utc)
    lifetime = expires_delta if expires_delta is not None else timedelta(minutes=JWT_EXPIRY_MINUTES)
    payload = {
        "sub": user.id,
        "role": user.role,
        "iat": int(issued_at.timestamp()),
        "exp": int((issued_at + lifetime).timestamp()),
    }
    return jwt.encode(payload, get_jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            get_jwt_secret(),
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "sub", "role"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(401, "SESSION_EXPIRED", "Session has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise ApiError(401, "UNAUTHENTICATED", "Invalid authentication token") from exc


def get_current_user(
    request: Request,
    db: psycopg.Connection = Depends(get_db),
) -> AuthenticatedUser:
    token = request.cookies.get(AUTH_COOKIE_NAME)
    if not token:
        raise ApiError(401, "UNAUTHENTICATED", "Authentication required")

    payload = decode_access_token(token)
    user_id = payload.get("sub")
    if not isinstance(user_id, str) or not user_id:
        raise ApiError(401, "UNAUTHENTICATED", "Invalid authentication token")

    row = db.execute(
        "SELECT id, username, role, display_name FROM users WHERE id = %s",
        (user_id,),
    ).fetchone()
    if row is None:
        raise ApiError(401, "UNAUTHENTICATED", "User not found")

    return AuthenticatedUser(**row)


def require_role(*roles: Role) -> Callable[[AuthenticatedUser], AuthenticatedUser]:
    allowed_roles = set(roles)

    def _require_role(
        current_user: AuthenticatedUser = Depends(get_current_user),
    ) -> AuthenticatedUser:
        if allowed_roles and current_user.role not in allowed_roles:
            raise ApiError(
                403,
                "FORBIDDEN",
                "You do not have permission to perform this action",
                details={"required_roles": sorted(allowed_roles)},
            )
        return current_user

    return _require_role


@router.post("/login", response_model=AuthenticatedUser)
def login(
    request: Request,
    response: Response,
    payload: LoginRequest,
    db: psycopg.Connection = Depends(get_db),
) -> AuthenticatedUser:
    # Use the direct socket peer rather than spoofable X-Forwarded-For headers.
    client_ip = request.client.host if request.client else "unknown"
    username = payload.username.strip()

    login_rate_limiter.check_allowed(client_ip, username)

    row = db.execute(
        "SELECT id, username, password_hash, role, display_name FROM users WHERE username = %s",
        (username,),
    ).fetchone()
    if row is None or not verify_password(row["password_hash"], payload.password):
        login_rate_limiter.record_attempt(client_ip, username, succeeded=False)
        raise ApiError(401, "INVALID_CREDENTIALS", "Invalid username or password")

    login_rate_limiter.record_attempt(client_ip, username, succeeded=True)
    user = AuthenticatedUser(
        id=row["id"],
        username=row["username"],
        role=row["role"],
        display_name=row["display_name"],
    )
    token = create_access_token(user)

    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=get_cookie_secure(),
        max_age=JWT_EXPIRY_MINUTES * 60,
        path="/",
    )
    return user


@router.post("/logout")
def logout(response: Response) -> dict[str, str]:
    response.delete_cookie(
        key=AUTH_COOKIE_NAME,
        httponly=True,
        samesite="lax",
        secure=get_cookie_secure(),
        path="/",
    )
    return {"status": "ok"}


@router.get("/me", response_model=AuthenticatedUser)
def me(
    current_user: AuthenticatedUser = Depends(require_role()),
) -> AuthenticatedUser:
    return current_user
