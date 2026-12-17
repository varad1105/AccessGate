from datetime import date
from typing import Any, Literal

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
