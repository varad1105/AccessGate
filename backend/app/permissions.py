from typing import Any
from uuid import UUID

import psycopg

from app.auth import AuthenticatedUser
from app.errors import ApiError

REQUEST_COLUMNS = (
    "id, dataset_id, consumer_id, purpose, requested_days, granted_days, "
    "status, decided_by, decided_at, expires_at, created_at, version"
)


def assert_can_write(user: AuthenticatedUser) -> None:
    if user.role == "auditor":
        raise ApiError(403, "FORBIDDEN", "Auditors have read-only access")


def is_dataset_owner(db: psycopg.Connection, dataset_id: str, owner_id: str) -> bool:
    row = db.execute(
        "SELECT 1 FROM dataset_owners WHERE dataset_id = %s AND person_name = %s",
        (dataset_id, owner_id),
    ).fetchone()
    return row is not None


def _fetch_request(db: psycopg.Connection, request_id: UUID | str) -> dict[str, Any] | None:
    try:
        parsed_id = str(request_id if isinstance(request_id, UUID) else UUID(request_id))
    except ValueError:
        return None
    return db.execute(
        f"SELECT {REQUEST_COLUMNS} FROM access_requests WHERE id = %s",
        (parsed_id,),
    ).fetchone()


def get_request_for_read(
    db: psycopg.Connection,
    request_id: UUID | str,
    user: AuthenticatedUser,
) -> dict[str, Any]:
    row = _fetch_request(db, request_id)
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Access request not found")

    if user.role == "auditor":
        return row

    if user.role == "consumer":
        # Return 404 rather than 403 so consumers cannot probe whether another consumer's ID exists.
        if row["consumer_id"] != user.id:
            raise ApiError(404, "NOT_FOUND", "Access request not found")
        return row

    if user.role == "owner":
        if not is_dataset_owner(db, row["dataset_id"], user.id):
            raise ApiError(404, "NOT_FOUND", "Access request not found")
        return row

    raise ApiError(403, "FORBIDDEN", "Insufficient permissions")


def get_request_for_consumer_action(
    db: psycopg.Connection,
    request_id: UUID | str,
    user: AuthenticatedUser,
) -> dict[str, Any]:
    assert_can_write(user)
    if user.role != "consumer":
        raise ApiError(403, "FORBIDDEN", "Only consumers can perform this action")

    row = _fetch_request(db, request_id)
    # Return 404 rather than 403 so consumers cannot probe other consumers' request IDs.
    if row is None or row["consumer_id"] != user.id:
        raise ApiError(404, "NOT_FOUND", "Access request not found")
    return row


def get_request_for_owner_decision(
    db: psycopg.Connection,
    request_id: UUID | str,
    user: AuthenticatedUser,
) -> dict[str, Any]:
    assert_can_write(user)
    if user.role != "owner":
        raise ApiError(403, "FORBIDDEN", "Only dataset owners can decide requests")

    row = _fetch_request(db, request_id)
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Access request not found")

    if not is_dataset_owner(db, row["dataset_id"], user.id):
        raise ApiError(403, "FORBIDDEN", "You are not an owner of this dataset")
    return row
