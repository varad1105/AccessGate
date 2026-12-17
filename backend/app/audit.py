from collections.abc import Iterator
import csv
from datetime import datetime
import io
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
import psycopg
from pydantic import BaseModel

from app.auth import AuthenticatedUser, require_role
from app.database import get_db, open_app_connection
from app.errors import ApiError
from app.requests import ALLOWED_STATUSES

router = APIRouter(prefix="/api", tags=["audit"])

CSV_COLUMNS = (
    "id",
    "at",
    "request_id",
    "dataset_id",
    "dataset_name",
    "consumer_id",
    "actor_id",
    "actor_label",
    "from_state",
    "to_state",
    "reason",
    "requested_days",
    "granted_days",
)
FORMULA_PREFIXES = ("=", "+", "-", "@")


class AuditItem(BaseModel):
    id: int
    request_id: str
    dataset_id: str
    dataset_name: str
    consumer_id: str
    actor_id: str | None
    actor_label: str
    at: datetime
    from_state: str | None
    to_state: str
    reason: str
    requested_days: int
    granted_days: int | None


class AuditListResponse(BaseModel):
    items: list[AuditItem]
    total: int
    page: int
    page_size: int


def sanitize_csv_cell(value: Any) -> str:
    if value is None:
        return ""
    text = value.isoformat() if isinstance(value, datetime) else str(value)
    # Prefix spreadsheet formula triggers so Excel/Sheets cannot evaluate untrusted text.
    if text and text[0] in FORMULA_PREFIXES:
        return f"'{text}"
    return text


def _parse_states(raw_values: list[str] | None, *, allow_created: bool = False) -> list[str] | None:
    if raw_values is None:
        return None

    allowed_states = (*ALLOWED_STATUSES, *(('created',) if allow_created else ()))
    parsed: list[str] = []
    seen: set[str] = set()
    for raw in raw_values:
        for part in raw.split(","):
            token = part.strip()
            if token not in allowed_states:
                raise ApiError(
                    422,
                    "VALIDATION_ERROR",
                    "Invalid state filter",
                    details={"invalid": token, "allowed": list(allowed_states)},
                )
            if token not in seen:
                seen.add(token)
                parsed.append(token)
    return parsed or None


def _build_audit_where_clause(
    user: AuthenticatedUser,
    *,
    actor: str | None,
    state: list[str] | None,
    from_state: list[str] | None,
    from_time: datetime | None,
    to_time: datetime | None,
    dataset: str | None,
    request_id: str | None,
) -> tuple[str, list[Any]]:
    if from_time is not None and to_time is not None and from_time > to_time:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "'from' timestamp must be earlier than or equal to 'to'",
        )

    states = _parse_states(state)
    from_states = _parse_states(from_state, allow_created=True)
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

    actor_term = actor.strip() if actor is not None else ""
    if actor_term:
        conditions.append("(a.actor_id = %s OR lower(a.actor_label) = lower(%s))")
        params.extend([actor_term, actor_term])

    if states:
        conditions.append("a.to_state = ANY(%s)")
        params.append(states)

    if from_states:
        # The first row of a request has no previous status, so from_state is NULL.
        # The UI calls that starting point "created"; it is not a stored status.
        include_created = "created" in from_states
        previous_states = [value for value in from_states if value != "created"]
        if include_created and previous_states:
            conditions.append("(a.from_state IS NULL OR a.from_state = ANY(%s))")
            params.append(previous_states)
        elif include_created:
            conditions.append("a.from_state IS NULL")
        else:
            conditions.append("a.from_state = ANY(%s)")
            params.append(previous_states)

    if from_time is not None:
        conditions.append("a.at >= %s")
        params.append(from_time)

    if to_time is not None:
        conditions.append("a.at <= %s")
        params.append(to_time)

    dataset_term = dataset.strip() if dataset is not None else ""
    if dataset_term:
        conditions.append("(r.dataset_id = %s OR lower(d.name) = lower(%s))")
        params.extend([dataset_term, dataset_term])

    if request_id is not None and request_id.strip():
        try:
            parsed_request_id = str(UUID(request_id.strip()))
        except ValueError as exc:
            raise ApiError(
                422,
                "VALIDATION_ERROR",
                "request_id must be a valid UUID",
            ) from exc
        conditions.append("a.request_id = %s")
        params.append(parsed_request_id)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    return where_sql, params


AUDIT_SELECT_SQL = """
    SELECT
        a.id,
        a.request_id::text AS request_id,
        r.dataset_id,
        d.name AS dataset_name,
        r.consumer_id,
        a.actor_id,
        a.actor_label,
        a.at,
        a.from_state,
        a.to_state,
        a.reason,
        a.requested_days,
        a.granted_days
    FROM audit_log a
    JOIN access_requests r ON r.id = a.request_id
    JOIN datasets d ON d.id = r.dataset_id
"""


@router.get("/audit", response_model=AuditListResponse)
def list_audit_log(
    actor: str | None = Query(default=None, max_length=64),
    state: list[str] | None = Query(default=None),
    to_state: list[str] | None = Query(default=None),
    from_state: list[str] | None = Query(default=None),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    dataset: str | None = Query(default=None, max_length=128),
    request_id: str | None = Query(default=None, max_length=64),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    user: AuthenticatedUser = Depends(require_role("consumer", "owner", "auditor")),
    db: psycopg.Connection = Depends(get_db),
) -> AuditListResponse:
    where_sql, params = _build_audit_where_clause(
        user,
        actor=actor,
        # `to_state` is the timeline filter. `state` stays so older clients keep working.
        state=to_state if to_state is not None else state,
        from_state=from_state,
        from_time=from_time,
        to_time=to_time,
        dataset=dataset,
        request_id=request_id,
    )

    total_row = db.execute(
        f"""
        SELECT COUNT(*) AS total
        FROM audit_log a
        JOIN access_requests r ON r.id = a.request_id
        JOIN datasets d ON d.id = r.dataset_id
        {where_sql}
        """,
        params,
    ).fetchone()
    total = int(total_row["total"]) if total_row is not None else 0

    offset = (page - 1) * page_size
    rows = db.execute(
        f"""
        {AUDIT_SELECT_SQL}
        {where_sql}
        ORDER BY a.at DESC, a.id DESC
        LIMIT %s OFFSET %s
        """,
        [*params, page_size, offset],
    ).fetchall()

    return AuditListResponse(
        items=[AuditItem(**row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/audit.csv")
def export_audit_csv(
    actor: str | None = Query(default=None, max_length=64),
    state: list[str] | None = Query(default=None),
    to_state: list[str] | None = Query(default=None),
    from_state: list[str] | None = Query(default=None),
    from_time: datetime | None = Query(default=None, alias="from"),
    to_time: datetime | None = Query(default=None, alias="to"),
    dataset: str | None = Query(default=None, max_length=128),
    request_id: str | None = Query(default=None, max_length=64),
    user: AuthenticatedUser = Depends(require_role("consumer", "owner", "auditor")),
) -> StreamingResponse:
    where_sql, params = _build_audit_where_clause(
        user,
        actor=actor,
        state=to_state if to_state is not None else state,
        from_state=from_state,
        from_time=from_time,
        to_time=to_time,
        dataset=dataset,
        request_id=request_id,
    )

    def stream_rows() -> Iterator[str]:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(CSV_COLUMNS)
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)

        # Open connection inside the generator so it remains alive for the full stream.
        with open_app_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    {AUDIT_SELECT_SQL}
                    {where_sql}
                    ORDER BY a.at DESC, a.id DESC
                    """,
                    params,
                )
                while True:
                    batch = cur.fetchmany(200)
                    if not batch:
                        break
                    for row in batch:
                        writer.writerow(
                            [sanitize_csv_cell(row[column]) for column in CSV_COLUMNS]
                        )
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate(0)

    return StreamingResponse(
        stream_rows(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit.csv"'},
    )
