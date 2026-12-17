from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query
import psycopg
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, field_validator, model_validator

from app.auth import AuthenticatedUser, require_role
from app.config import get_day_seconds
from app.database import get_db
from app.errors import ApiError
from app.permissions import is_dataset_owner

RequestStatus = Literal["pending", "approved", "denied", "revoked", "expired"]
ALLOWED_STATUSES = ("pending", "approved", "denied", "revoked", "expired")

# Central request state machine; only listed transitions are permitted.
ALLOWED_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("approved", "denied"),
    "approved": ("revoked", "expired"),
    "denied": (),
    "revoked": (),
    "expired": (),
}

router = APIRouter(prefix="/api/requests", tags=["requests"])


class CreateRequestBody(BaseModel):
    dataset_id: str = Field(min_length=1, max_length=64)
    purpose: str
    days: int = Field(ge=1, le=90)

    @field_validator("purpose")
    @classmethod
    def validate_purpose(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 20:
            raise ValueError("purpose must be at least 20 characters after trimming")
        if len(trimmed) > 2000:
            raise ValueError("purpose must be at most 2000 characters")
        return trimmed


class ApproveRequestBody(BaseModel):
    granted_days: int | None = Field(default=None, ge=1, le=90)
    reason: str = Field(default="", max_length=1000)

    @field_validator("reason")
    @classmethod
    def trim_reason(cls, value: str) -> str:
        return value.strip()


class ReasonRequiredBody(BaseModel):
    reason: str

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("reason is required")
        if len(trimmed) > 1000:
            raise ValueError("reason must be at most 1000 characters")
        return trimmed


class BulkDecisionBody(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=50)
    action: Literal["approve", "deny"]
    reason: str = Field(default="", max_length=1000)
    granted_days: int | None = Field(default=None, ge=1, le=90)

    @model_validator(mode="after")
    def validate_action_reason(self) -> "BulkDecisionBody":
        self.reason = self.reason.strip()
        if self.action == "deny" and not self.reason:
            raise ValueError("reason is required when action is deny")
        return self


class AuditLogEntry(BaseModel):
    id: int
    request_id: str
    actor_id: str | None
    actor_label: str
    at: datetime
    from_state: str | None
    to_state: str
    reason: str
    requested_days: int
    granted_days: int | None


class AccessRequestItem(BaseModel):
    id: str
    dataset_id: str
    dataset_name: str
    dataset_layer: str
    dataset_sensitivity: str
    consumer_id: str
    consumer_name: str
    purpose: str
    requested_days: int
    granted_days: int | None
    status: RequestStatus
    decided_by: str | None
    decided_by_name: str | None
    decided_at: datetime | None
    expires_at: datetime | None
    created_at: datetime
    version: int


class AccessRequestDetail(AccessRequestItem):
    audit_log: list[AuditLogEntry]


class AccessRequestListResponse(BaseModel):
    items: list[AccessRequestItem]
    total: int
    page: int
    page_size: int


class BulkDecisionItemResult(BaseModel):
    id: str
    ok: bool
    status: RequestStatus | None = None
    granted_days: int | None = None
    error: dict[str, Any] | None = None


def validate_transition(from_state: str, to_state: str) -> None:
    allowed = ALLOWED_TRANSITIONS.get(from_state, ())
    if to_state not in allowed:
        raise ApiError(
            409,
            "INVALID_TRANSITION",
            f"Cannot transition request from '{from_state}' to '{to_state}'",
            details={"from_state": from_state, "to_state": to_state},
        )


def _parse_uuid(raw_id: str) -> str | None:
    try:
        return str(UUID(raw_id))
    except ValueError:
        return None


def _parse_statuses(raw_values: list[str] | None) -> list[str] | None:
    if raw_values is None:
        return None

    parsed: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        for part in raw.split(","):
            token = part.strip()
            if token not in ALLOWED_STATUSES:
                raise ApiError(
                    422,
                    "VALIDATION_ERROR",
                    "Invalid status filter",
                    details={"invalid": token, "allowed": list(ALLOWED_STATUSES)},
                )
            if token not in seen:
                seen.add(token)
                parsed.append(token)
    return parsed or None


def _fetch_request_item(db: psycopg.Connection, request_id: str) -> AccessRequestItem:
    row = db.execute(
        """
        SELECT
            r.id::text AS id,
            r.dataset_id,
            d.name AS dataset_name,
            d.layer AS dataset_layer,
            d.sensitivity AS dataset_sensitivity,
            r.consumer_id,
            c.display_name AS consumer_name,
            r.purpose,
            r.requested_days,
            r.granted_days,
            r.status,
            r.decided_by,
            decider.display_name AS decided_by_name,
            r.decided_at,
            r.expires_at,
            r.created_at,
            r.version
        FROM access_requests r
        JOIN datasets d ON d.id = r.dataset_id
        JOIN users c ON c.id = r.consumer_id
        LEFT JOIN users decider ON decider.id = r.decided_by
        WHERE r.id = %s
        """,
        (request_id,),
    ).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Access request not found")
    return AccessRequestItem(**row)


def record_transition_audit_and_events(
    db: psycopg.Connection,
    *,
    request_id: str,
    dataset_id: str,
    consumer_id: str,
    actor_id: str | None,
    actor_label: str,
    from_state: str | None,
    to_state: str,
    reason: str,
    requested_days: int,
    granted_days: int | None,
    event_type: str,
) -> None:
    db.execute(
        """
        INSERT INTO audit_log (
            request_id, actor_id, actor_label, from_state, to_state,
            reason, requested_days, granted_days
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            request_id,
            actor_id,
            actor_label,
            from_state,
            to_state,
            reason,
            requested_days,
            granted_days,
        ),
    )

    # Notify only users that exist in `users` (dataset_owners also holds non-login owner names).
    recipient_rows = db.execute(
        """
        SELECT id FROM users WHERE id = %s
        UNION
        SELECT u.id FROM dataset_owners o
        JOIN users u ON u.id = o.person_name
        WHERE o.dataset_id = %s
        UNION
        SELECT id FROM users WHERE role = 'auditor'
        """,
        (consumer_id, dataset_id),
    ).fetchall()

    payload = Jsonb(
        {
            "request_id": request_id,
            "dataset_id": dataset_id,
            "from_state": from_state,
            "status": to_state,
            "actor_id": actor_id,
            "actor_label": actor_label,
            "granted_days": granted_days,
            "reason": reason,
        }
    )
    for recipient in recipient_rows:
        db.execute(
            """
            INSERT INTO events (user_id, request_id, type, payload)
            VALUES (%s, %s, %s, %s)
            """,
            (recipient["id"], request_id, event_type, payload),
        )


def _insert_audit_and_events(
    db: psycopg.Connection,
    *,
    request_id: str,
    dataset_id: str,
    consumer_id: str,
    actor: AuthenticatedUser,
    from_state: str | None,
    to_state: str,
    reason: str,
    requested_days: int,
    granted_days: int | None,
    event_type: str,
) -> None:
    record_transition_audit_and_events(
        db,
        request_id=request_id,
        dataset_id=dataset_id,
        consumer_id=consumer_id,
        actor_id=actor.id,
        actor_label=actor.display_name,
        from_state=from_state,
        to_state=to_state,
        reason=reason,
        requested_days=requested_days,
        granted_days=granted_days,
        event_type=event_type,
    )


def _load_already_decided_details(db: psycopg.Connection, request_id: str) -> dict[str, Any]:
    row = db.execute(
        """
        SELECT
            r.status,
            COALESCE(u.display_name, a.actor_label) AS decided_by_name,
            COALESCE(r.decided_at, a.at) AS decided_at,
            COALESCE(r.granted_days, a.granted_days) AS granted_days,
            COALESCE(a.reason, '') AS reason
        FROM access_requests r
        LEFT JOIN LATERAL (
            SELECT actor_id, actor_label, at, granted_days, reason
            FROM audit_log
            WHERE request_id = r.id
            ORDER BY id DESC
            LIMIT 1
        ) a ON true
        LEFT JOIN users u ON u.id = COALESCE(r.decided_by, a.actor_id)
        WHERE r.id = %s
        """,
        (request_id,),
    ).fetchone()
    if row is None:
        return {}
    decided_at = row["decided_at"].isoformat() if row["decided_at"] is not None else None
    return {
        "status": row["status"],
        "decided_by_name": row["decided_by_name"],
        "decided_at": decided_at,
        "granted_days": row["granted_days"],
        "reason": row["reason"],
    }


def _decide_pending_request(
    db: psycopg.Connection,
    *,
    raw_request_id: str,
    owner: AuthenticatedUser,
    target_status: Literal["approved", "denied"],
    reason: str,
    granted_days: int | None,
    clamp_granted_days: bool = False,
) -> AccessRequestItem:
    parsed_id = _parse_uuid(raw_request_id)
    if parsed_id is None:
        raise ApiError(404, "NOT_FOUND", "Access request not found")

    existing = db.execute(
        """
        SELECT id::text AS id, dataset_id, consumer_id, requested_days, status
        FROM access_requests
        WHERE id = %s
        """,
        (parsed_id,),
    ).fetchone()
    if existing is None:
        raise ApiError(404, "NOT_FOUND", "Access request not found")

    if not is_dataset_owner(db, existing["dataset_id"], owner.id):
        raise ApiError(403, "FORBIDDEN", "You are not an owner of this dataset")

    validate_transition("pending", target_status)

    effective_granted_days: int | None = None
    if target_status == "approved":
        if granted_days is None:
            effective_granted_days = existing["requested_days"]
        elif clamp_granted_days:
            effective_granted_days = min(granted_days, existing["requested_days"])
        elif granted_days < 1 or granted_days > existing["requested_days"]:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                f"granted_days must be between 1 and {existing['requested_days']}",
                details={
                    "requested_days": existing["requested_days"],
                    "granted_days": granted_days,
                },
            )
        else:
            effective_granted_days = granted_days

        expiry_seconds = effective_granted_days * get_day_seconds()
        updated = db.execute(
            """
            UPDATE access_requests
            SET status = 'approved',
                decided_by = %s,
                decided_at = now(),
                granted_days = %s,
                expires_at = now() + make_interval(secs => %s),
                version = version + 1
            WHERE id = %s AND status = 'pending'
            RETURNING id::text AS id, dataset_id, consumer_id, requested_days, granted_days, status
            """,
            (owner.id, effective_granted_days, expiry_seconds, parsed_id),
        ).fetchone()
        event_type = "request.approved"
    else:
        updated = db.execute(
            """
            UPDATE access_requests
            SET status = 'denied',
                decided_by = %s,
                decided_at = now(),
                granted_days = NULL,
                expires_at = NULL,
                version = version + 1
            WHERE id = %s AND status = 'pending'
            RETURNING id::text AS id, dataset_id, consumer_id, requested_days, granted_days, status
            """,
            (owner.id, parsed_id),
        ).fetchone()
        event_type = "request.denied"

    if updated is None:
        details = _load_already_decided_details(db, parsed_id)
        raise ApiError(
            409,
            "ALREADY_DECIDED",
            "Request has already been decided",
            details=details,
        )

    _insert_audit_and_events(
        db,
        request_id=parsed_id,
        dataset_id=updated["dataset_id"],
        consumer_id=updated["consumer_id"],
        actor=owner,
        from_state="pending",
        to_state=target_status,
        reason=reason,
        requested_days=updated["requested_days"],
        granted_days=updated["granted_days"],
        event_type=event_type,
    )
    return _fetch_request_item(db, parsed_id)


@router.post("", response_model=AccessRequestItem, status_code=201)
def create_request(
    body: CreateRequestBody,
    user: AuthenticatedUser = Depends(require_role("consumer")),
    db: psycopg.Connection = Depends(get_db),
) -> AccessRequestItem:
    request_id = str(uuid4())
    with db.transaction():
        dataset = db.execute(
            "SELECT id FROM datasets WHERE id = %s",
            (body.dataset_id,),
        ).fetchone()
        if dataset is None:
            raise ApiError(404, "NOT_FOUND", "Dataset not found")

        duplicate = db.execute(
            """
            SELECT id FROM access_requests
            WHERE consumer_id = %s AND dataset_id = %s AND status IN ('pending', 'approved')
            """,
            (user.id, body.dataset_id),
        ).fetchone()
        if duplicate is not None:
            raise ApiError(
                409,
                "DUPLICATE",
                "An active request already exists for this dataset",
                details={"dataset_id": body.dataset_id},
            )

        try:
            db.execute(
                """
                INSERT INTO access_requests (
                    id, dataset_id, consumer_id, purpose, requested_days, status
                )
                VALUES (%s, %s, %s, %s, %s, 'pending')
                """,
                (request_id, body.dataset_id, user.id, body.purpose, body.days),
            )
        except psycopg.errors.UniqueViolation as exc:
            raise ApiError(
                409,
                "DUPLICATE",
                "An active request already exists for this dataset",
                details={"dataset_id": body.dataset_id},
            ) from exc

        _insert_audit_and_events(
            db,
            request_id=request_id,
            dataset_id=body.dataset_id,
            consumer_id=user.id,
            actor=user,
            from_state=None,
            to_state="pending",
            reason="",
            requested_days=body.days,
            granted_days=None,
            event_type="request.created",
        )
        return _fetch_request_item(db, request_id)


@router.get("", response_model=AccessRequestListResponse)
def list_requests(
    status: list[str] | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: AuthenticatedUser = Depends(require_role("consumer", "owner", "auditor")),
    db: psycopg.Connection = Depends(get_db),
) -> AccessRequestListResponse:
    statuses = _parse_statuses(status)
    conditions: list[str] = []
    params: list[Any] = []

    if user.role == "consumer":
        conditions.append("r.consumer_id = %s")
        params.append(user.id)
    elif user.role == "owner":
        conditions.append(
            "EXISTS (SELECT 1 FROM dataset_owners o WHERE o.dataset_id = r.dataset_id AND o.person_name = %s)"
        )
        params.append(user.id)

    if statuses:
        conditions.append("r.status = ANY(%s)")
        params.append(statuses)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    total_row = db.execute(
        f"SELECT COUNT(*) AS total FROM access_requests r {where_sql}",
        params,
    ).fetchone()
    total = int(total_row["total"]) if total_row is not None else 0

    offset = (page - 1) * page_size
    rows = db.execute(
        f"""
        SELECT
            r.id::text AS id,
            r.dataset_id,
            d.name AS dataset_name,
            d.layer AS dataset_layer,
            d.sensitivity AS dataset_sensitivity,
            r.consumer_id,
            c.display_name AS consumer_name,
            r.purpose,
            r.requested_days,
            r.granted_days,
            r.status,
            r.decided_by,
            decider.display_name AS decided_by_name,
            r.decided_at,
            r.expires_at,
            r.created_at,
            r.version
        FROM access_requests r
        JOIN datasets d ON d.id = r.dataset_id
        JOIN users c ON c.id = r.consumer_id
        LEFT JOIN users decider ON decider.id = r.decided_by
        {where_sql}
        ORDER BY r.created_at DESC, r.id DESC
        LIMIT %s OFFSET %s
        """,
        [*params, page_size, offset],
    ).fetchall()

    return AccessRequestListResponse(
        items=[AccessRequestItem(**row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.post("/bulk-decision", response_model=list[BulkDecisionItemResult])
def bulk_decision(
    body: BulkDecisionBody,
    owner: AuthenticatedUser = Depends(require_role("owner")),
    db: psycopg.Connection = Depends(get_db),
) -> list[BulkDecisionItemResult]:
    target_status: Literal["approved", "denied"] = (
        "approved" if body.action == "approve" else "denied"
    )
    results: list[BulkDecisionItemResult] = []

    for raw_id in body.ids:
        try:
            # Each request runs in its own transaction so one failure never rolls back the rest.
            with db.transaction():
                updated = _decide_pending_request(
                    db,
                    raw_request_id=raw_id,
                    owner=owner,
                    target_status=target_status,
                    reason=body.reason,
                    granted_days=body.granted_days,
                    clamp_granted_days=True,
                )
            results.append(
                BulkDecisionItemResult(
                    id=raw_id,
                    ok=True,
                    status=updated.status,
                    granted_days=updated.granted_days,
                    error=None,
                )
            )
        except ApiError as exc:
            results.append(
                BulkDecisionItemResult(
                    id=raw_id,
                    ok=False,
                    status=None,
                    granted_days=None,
                    error={
                        "code": exc.code,
                        "message": exc.message,
                        "details": exc.details,
                    },
                )
            )

    return results


@router.get("/{request_id}", response_model=AccessRequestDetail)
def get_request_detail(
    request_id: str,
    user: AuthenticatedUser = Depends(require_role("consumer", "owner", "auditor")),
    db: psycopg.Connection = Depends(get_db),
) -> AccessRequestDetail:
    parsed_id = _parse_uuid(request_id)
    if parsed_id is None:
        raise ApiError(404, "NOT_FOUND", "Access request not found")

    item = _fetch_request_item(db, parsed_id)
    if user.role == "consumer" and item.consumer_id != user.id:
        raise ApiError(404, "NOT_FOUND", "Access request not found")
    if user.role == "owner" and not is_dataset_owner(db, item.dataset_id, user.id):
        raise ApiError(404, "NOT_FOUND", "Access request not found")

    audit_rows = db.execute(
        """
        SELECT
            id,
            request_id::text AS request_id,
            actor_id,
            actor_label,
            at,
            from_state,
            to_state,
            reason,
            requested_days,
            granted_days
        FROM audit_log
        WHERE request_id = %s
        ORDER BY at ASC, id ASC
        """,
        (parsed_id,),
    ).fetchall()

    return AccessRequestDetail(
        **item.model_dump(),
        audit_log=[AuditLogEntry(**row) for row in audit_rows],
    )


@router.post("/{request_id}/approve", response_model=AccessRequestItem)
def approve_request(
    request_id: str,
    body: ApproveRequestBody | None = None,
    owner: AuthenticatedUser = Depends(require_role("owner")),
    db: psycopg.Connection = Depends(get_db),
) -> AccessRequestItem:
    payload = body or ApproveRequestBody()
    with db.transaction():
        return _decide_pending_request(
            db,
            raw_request_id=request_id,
            owner=owner,
            target_status="approved",
            reason=payload.reason,
            granted_days=payload.granted_days,
            clamp_granted_days=False,
        )


@router.post("/{request_id}/deny", response_model=AccessRequestItem)
def deny_request(
    request_id: str,
    body: ReasonRequiredBody,
    owner: AuthenticatedUser = Depends(require_role("owner")),
    db: psycopg.Connection = Depends(get_db),
) -> AccessRequestItem:
    with db.transaction():
        return _decide_pending_request(
            db,
            raw_request_id=request_id,
            owner=owner,
            target_status="denied",
            reason=body.reason,
            granted_days=None,
            clamp_granted_days=False,
        )


@router.post("/{request_id}/revoke", response_model=AccessRequestItem)
def revoke_request(
    request_id: str,
    body: ReasonRequiredBody,
    owner: AuthenticatedUser = Depends(require_role("owner")),
    db: psycopg.Connection = Depends(get_db),
) -> AccessRequestItem:
    parsed_id = _parse_uuid(request_id)
    if parsed_id is None:
        raise ApiError(404, "NOT_FOUND", "Access request not found")

    with db.transaction():
        existing = db.execute(
            """
            SELECT id::text AS id, dataset_id, consumer_id, requested_days, granted_days, status
            FROM access_requests
            WHERE id = %s
            """,
            (parsed_id,),
        ).fetchone()
        if existing is None:
            raise ApiError(404, "NOT_FOUND", "Access request not found")

        if not is_dataset_owner(db, existing["dataset_id"], owner.id):
            raise ApiError(403, "FORBIDDEN", "You are not an owner of this dataset")

        validate_transition(existing["status"], "revoked")

        updated = db.execute(
            """
            UPDATE access_requests
            SET status = 'revoked',
                version = version + 1
            WHERE id = %s AND status = 'approved'
            RETURNING id::text AS id, dataset_id, consumer_id, requested_days, granted_days, status
            """,
            (parsed_id,),
        ).fetchone()

        if updated is None:
            latest = db.execute(
                "SELECT status FROM access_requests WHERE id = %s",
                (parsed_id,),
            ).fetchone()
            current_status = latest["status"] if latest is not None else existing["status"]
            validate_transition(current_status, "revoked")
            raise ApiError(409, "INVALID_TRANSITION", "Cannot revoke request")

        _insert_audit_and_events(
            db,
            request_id=parsed_id,
            dataset_id=updated["dataset_id"],
            consumer_id=updated["consumer_id"],
            actor=owner,
            from_state="approved",
            to_state="revoked",
            reason=body.reason,
            requested_days=updated["requested_days"],
            granted_days=updated["granted_days"],
            event_type="request.revoked",
        )
        return _fetch_request_item(db, parsed_id)
