import os

AUTH_COOKIE_NAME = "access_token"
JWT_ALGORITHM = "HS256"
JWT_EXPIRY_MINUTES = 30


def get_database_url() -> str:
    database_url = os.environ.get("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    return database_url


def get_jwt_secret() -> str:
    secret = os.environ.get("JWT_SECRET", "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET environment variable is not set")
    return secret


def get_cookie_secure() -> bool:
    raw = os.environ.get("COOKIE_SECURE", "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def get_day_seconds() -> int:
    raw = os.environ.get("DAY_SECONDS", "86400").strip()
    value = int(raw)
    if value <= 0:
        raise ValueError("DAY_SECONDS must be a positive integer")
    return value
