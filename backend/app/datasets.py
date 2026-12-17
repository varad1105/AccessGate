from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
import psycopg
from pydantic import BaseModel

from app.auth import AuthenticatedUser, require_role
from app.database import get_db
from app.errors import ApiError

ALLOWED_SENSITIVITIES = ("public", "internal", "personal", "restricted")
Layer = Literal["source", "raw", "clean", "joined", "mart", "export"]

router = APIRouter(prefix="/api", tags=["datasets"])


class DatasetItem(BaseModel):
    id: str
    name: str
    layer: Layer
    sensitivity: Literal["public", "internal", "personal", "restricted"]
    description: str
    row_count_approx: int
    last_updated: date
    owners: list[str]


class DatasetListResponse(BaseModel):
    items: list[DatasetItem]
    total: int
    page: int
    page_size: int


class GraphNode(BaseModel):
    id: str
    name: str
    layer: Layer
    sensitivity: Literal["public", "internal", "personal", "restricted"]
    owners: list[str]


class GraphEdge(BaseModel):
    source: str
    target: str


class GraphResponse(BaseModel):
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class ImpactDownstream(BaseModel):
    id: str
    name: str
    layer: Layer
    sensitivity: Literal["public", "internal", "personal", "restricted"]
    depth: int


class ImpactRequest(BaseModel):
    id: UUID
    dataset_id: str
    consumer: str
    granted_days: int
    expires_at: datetime


class DatasetImpactResponse(BaseModel):
    dataset: DatasetItem
    downstream: list[ImpactDownstream]
    affected_requests: list[ImpactRequest]
    counts: dict[str, int]


def _escape_ilike(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _parse_sensitivities(raw_values: list[str] | None) -> list[str] | None:
    if raw_values is None:
        return None

    parsed: list[str] = []
    seen: set[str] = set()
    # Support both repeated (?sensitivity=public&sensitivity=internal) and comma-separated values.
    for raw in raw_values:
        for part in raw.split(","):
            token = part.strip()
            if token not in ALLOWED_SENSITIVITIES:
                raise ApiError(
                    422,
                    "VALIDATION_ERROR",
                    "Invalid sensitivity filter",
                    details={
                        "invalid": token,
                        "allowed": list(ALLOWED_SENSITIVITIES),
                    },
                )
            if token not in seen:
                seen.add(token)
                parsed.append(token)
    return parsed or None


@router.get("/datasets", response_model=DatasetListResponse)
def list_datasets(
    q: str | None = Query(default=None, max_length=200),
    sensitivity: list[str] | None = Query(default=None),
    layer: Layer | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _: AuthenticatedUser = Depends(require_role()),
    db: psycopg.Connection = Depends(get_db),
) -> DatasetListResponse:
    sensitivities = _parse_sensitivities(sensitivity)
    search_term = q.strip() if q is not None else ""

    conditions: list[str] = []
    params: list[Any] = []

    if search_term:
        pattern = f"%{_escape_ilike(search_term)}%"
        conditions.append("(d.name ILIKE %s OR d.description ILIKE %s)")
        params.extend([pattern, pattern])

    if sensitivities:
        conditions.append("d.sensitivity = ANY(%s)")
        params.append(sensitivities)

    if layer is not None:
        conditions.append("d.layer = %s")
        params.append(layer)

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    total_row = db.execute(
        f"SELECT COUNT(*) AS total FROM datasets d {where_sql}",
        params,
    ).fetchone()
    total = int(total_row["total"]) if total_row is not None else 0

    offset = (page - 1) * page_size
    rows = db.execute(
        f"""
        SELECT
            d.id,
            d.name,
            d.layer,
            d.sensitivity,
            d.description,
            d.row_count_approx,
            d.last_updated,
            COALESCE(
                ARRAY_AGG(o.person_name ORDER BY o.person_name)
                FILTER (WHERE o.person_name IS NOT NULL),
                '{{}}'
            ) AS owners
        FROM datasets d
        LEFT JOIN dataset_owners o ON o.dataset_id = d.id
        {where_sql}
        GROUP BY d.id
        ORDER BY d.id ASC
        LIMIT %s OFFSET %s
        """,
        [*params, page_size, offset],
    ).fetchall()

    return DatasetListResponse(
        items=[DatasetItem(**row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/datasets/{dataset_id}", response_model=DatasetItem)
def get_dataset(
    dataset_id: str = Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
    _: AuthenticatedUser = Depends(require_role()),
    db: psycopg.Connection = Depends(get_db),
) -> DatasetItem:
    row = db.execute(
        """
        SELECT
            d.id,
            d.name,
            d.layer,
            d.sensitivity,
            d.description,
            d.row_count_approx,
            d.last_updated,
            COALESCE(
                ARRAY_AGG(o.person_name ORDER BY o.person_name)
                FILTER (WHERE o.person_name IS NOT NULL),
                '{}'
            ) AS owners
        FROM datasets d
        LEFT JOIN dataset_owners o ON o.dataset_id = d.id
        WHERE d.id = %s
        GROUP BY d.id
        """,
        (dataset_id,),
    ).fetchone()
    if row is None:
        raise ApiError(404, "NOT_FOUND", "Dataset not found")
    return DatasetItem(**row)


@router.get("/graph", response_model=GraphResponse)
def get_graph(
    _: AuthenticatedUser = Depends(require_role()),
    db: psycopg.Connection = Depends(get_db),
) -> GraphResponse:
    node_rows = db.execute(
        """
        SELECT
            d.id,
            d.name,
            d.layer,
            d.sensitivity,
            COALESCE(
                ARRAY_AGG(o.person_name ORDER BY o.person_name)
                FILTER (WHERE o.person_name IS NOT NULL),
                '{}'
            ) AS owners
        FROM datasets d
        LEFT JOIN dataset_owners o ON o.dataset_id = d.id
        GROUP BY d.id
        ORDER BY d.id ASC
        """
    ).fetchall()
    edge_rows = db.execute(
        """
        SELECT source_id AS source, target_id AS target
        FROM edges
        ORDER BY source_id ASC, target_id ASC
        """
    ).fetchall()

    return GraphResponse(
        nodes=[GraphNode(**row) for row in node_rows],
        edges=[GraphEdge(**row) for row in edge_rows],
    )


@router.get("/datasets/{dataset_id}/impact", response_model=DatasetImpactResponse)
def get_dataset_impact(
    dataset_id: str = Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"),
    user: AuthenticatedUser = Depends(require_role("owner", "auditor")),
    db: psycopg.Connection = Depends(get_db),
) -> DatasetImpactResponse:
    rows = db.execute(
        """
        WITH RECURSIVE root AS (
            SELECT
                d.id,
                d.name,
                d.layer,
                d.sensitivity,
                d.description,
                d.row_count_approx,
                d.last_updated,
                ARRAY(
                    SELECT o.person_name
                    FROM dataset_owners o
                    WHERE o.dataset_id = d.id
                    ORDER BY o.person_name
                ) AS owners,
                EXISTS (
                    SELECT 1
                    FROM dataset_owners o
                    WHERE o.dataset_id = d.id AND o.person_name = %s
                ) AS is_owner
            FROM datasets d
            WHERE d.id = %s
        ), walk(dataset_id, depth, visited) AS (
            SELECT root.id, 0, ARRAY[root.id]::text[]
            FROM root
            UNION
            SELECT edge.target_id, walk.depth + 1, walk.visited || edge.target_id
            FROM walk
            JOIN edges edge ON edge.source_id = walk.dataset_id
            WHERE NOT edge.target_id = ANY(walk.visited)
        ), downstream AS (
            SELECT dataset_id, MIN(depth)::integer AS depth
            FROM walk
            WHERE depth > 0
            GROUP BY dataset_id
        ), targets AS (
            SELECT root.id AS dataset_id, 0 AS depth, true AS is_root
            FROM root
            UNION ALL
            SELECT downstream.dataset_id, downstream.depth, false AS is_root
            FROM downstream
        )
        SELECT
            root.id,
            root.name,
            root.layer,
            root.sensitivity,
            root.description,
            root.row_count_approx,
            root.last_updated,
            root.owners,
            root.is_owner,
            targets.dataset_id AS target_id,
            targets.depth,
            targets.is_root,
            target_dataset.id AS downstream_id,
            target_dataset.name AS downstream_name,
            target_dataset.layer AS downstream_layer,
            target_dataset.sensitivity AS downstream_sensitivity,
            request.id AS request_id,
            request.dataset_id AS request_dataset_id,
            consumer.display_name AS consumer,
            request.granted_days,
            request.expires_at
        FROM root
        JOIN targets ON true
        JOIN datasets target_dataset ON target_dataset.id = targets.dataset_id
        LEFT JOIN access_requests request
            ON request.dataset_id = targets.dataset_id
            AND request.status = 'approved'
            AND request.expires_at > now()
        LEFT JOIN users consumer ON consumer.id = request.consumer_id
        ORDER BY targets.is_root DESC, targets.depth, targets.dataset_id, request.id
        """,
        (user.id, dataset_id),
    ).fetchall()

    if not rows:
        raise ApiError(404, "NOT_FOUND", "Dataset not found")
    if user.role == "owner" and not rows[0]["is_owner"]:
        raise ApiError(403, "FORBIDDEN", "You are not an owner of this dataset")

    dataset = DatasetItem(
        **{field: rows[0][field] for field in DatasetItem.model_fields}
    )
    downstream_by_id: dict[str, ImpactDownstream] = {}
    requests_by_id: dict[UUID, ImpactRequest] = {}
    for row in rows:
        if not row["is_root"]:
            downstream_by_id[row["downstream_id"]] = ImpactDownstream(
                id=row["downstream_id"],
                name=row["downstream_name"],
                layer=row["downstream_layer"],
                sensitivity=row["downstream_sensitivity"],
                depth=row["depth"],
            )
        if row["request_id"] is not None:
            requests_by_id[row["request_id"]] = ImpactRequest(
                id=row["request_id"],
                dataset_id=row["request_dataset_id"],
                consumer=row["consumer"],
                granted_days=row["granted_days"],
                expires_at=row["expires_at"],
            )

    downstream = sorted(downstream_by_id.values(), key=lambda item: (item.depth, item.id))
    affected_requests = sorted(requests_by_id.values(), key=lambda item: str(item.id))
    return DatasetImpactResponse(
        dataset=dataset,
        downstream=downstream,
        affected_requests=affected_requests,
        counts={
            "downstream": len(downstream),
            "affected_requests": len(affected_requests),
        },
    )
