import os
from datetime import datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
import psycopg
import pytest

from app.config import get_database_url
from app.database import get_db, open_app_connection
from app.main import app
from app.rate_limit import login_rate_limiter
from app.seed import DEMO_PASSWORD, effective_owner_names, load_graph, main as seed_database


@pytest.fixture(scope="module", autouse=True)
def seeded_database() -> None:
    seed_database()


@pytest.fixture(autouse=True)
def reset_rate_limiter() -> None:
    login_rate_limiter.reset()


def _seed_password() -> str:
    return os.environ.get("SEED_PASSWORD", DEMO_PASSWORD)


def _login(client: TestClient, username: str) -> None:
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": _seed_password()},
    )
    assert res.status_code == 200


def _assert_error_shape(payload: dict, expected_code: str) -> None:
    assert set(payload.keys()) == {"code", "message", "details"}
    assert payload["code"] == expected_code
    assert isinstance(payload["message"], str) and payload["message"]


def test_dataset_and_graph_routes_require_authentication() -> None:
    client = TestClient(app)

    for path in ("/api/datasets", "/api/datasets/n0001", "/api/graph"):
        res = client.get(path)
        assert res.status_code == 401
        _assert_error_shape(res.json(), "UNAUTHENTICATED")


@pytest.mark.parametrize("username", ["c1", "anna", "aud"])
def test_any_logged_in_role_can_read_datasets_and_graph(username: str) -> None:
    client = TestClient(app)
    _login(client, username)

    assert client.get("/api/datasets").status_code == 200
    assert client.get("/api/datasets/n0001").status_code == 200
    assert client.get("/api/graph").status_code == 200


def test_list_datasets_search_filters_and_pagination() -> None:
    client = TestClient(app)
    _login(client, "c1")

    default_res = client.get("/api/datasets")
    assert default_res.status_code == 200
    default_body = default_res.json()
    assert default_body["total"] == 300
    assert default_body["page"] == 1
    assert len(default_body["items"]) == 20

    page_res = client.get("/api/datasets", params={"page": 2, "page_size": 50})
    assert page_res.status_code == 200
    page_body = page_res.json()
    assert page_body["total"] == 300
    assert page_body["page"] == 2
    assert len(page_body["items"]) == 50
    assert page_body["items"][0]["id"] > default_body["items"][-1]["id"]

    # Case-insensitive search across name and description
    name_search = client.get("/api/datasets", params={"q": "SOURCE_001"})
    assert name_search.status_code == 200
    assert [item["id"] for item in name_search.json()["items"]] == ["n0001"]

    desc_search = client.get("/api/datasets", params={"q": "STAGE", "page_size": 100})
    assert desc_search.status_code == 200
    assert desc_search.json()["total"] > 0

    # Escaped LIKE wildcards should not match everything
    wildcard_search = client.get("/api/datasets", params={"q": "%"})
    assert wildcard_search.status_code == 200
    assert wildcard_search.json()["total"] == 0

    # Multi sensitivity + layer filter
    filtered = client.get(
        "/api/datasets",
        params=[
            ("sensitivity", "public"),
            ("sensitivity", "restricted"),
            ("layer", "mart"),
            ("page_size", "100"),
        ],
    )
    assert filtered.status_code == 200
    filtered_body = filtered.json()
    assert filtered_body["total"] > 0
    assert all(
        item["sensitivity"] in {"public", "restricted"} and item["layer"] == "mart"
        for item in filtered_body["items"]
    )

    comma_filtered = client.get(
        "/api/datasets",
        params={"sensitivity": "public,restricted", "layer": "mart", "page_size": 100},
    )
    assert comma_filtered.status_code == 200
    assert comma_filtered.json()["total"] == filtered_body["total"]


def test_list_datasets_validates_params_with_422_error_shape() -> None:
    client = TestClient(app)
    _login(client, "c1")

    invalid_queries = [
        {"page": 0},
        {"page": -2},
        {"page": "abc"},
        {"page_size": 0},
        {"page_size": 101},
        {"sensitivity": "secret"},
        {"sensitivity": "public,secret"},
        {"layer": "unknown_layer"},
    ]
    for params in invalid_queries:
        res = client.get("/api/datasets", params=params)
        assert res.status_code == 422, f"Expected 422 for {params}, got {res.status_code}"
        _assert_error_shape(res.json(), "VALIDATION_ERROR")


def test_get_dataset_detail_returns_owners_and_handles_missing() -> None:
    client = TestClient(app)
    _login(client, "anna")

    graph = load_graph()
    first_node = graph["nodes"][0]

    res = client.get(f"/api/datasets/{first_node['id']}")
    assert res.status_code == 200
    body = res.json()
    assert body["id"] == first_node["id"]
    assert body["name"] == first_node["name"]
    assert body["layer"] == first_node["layer"]
    assert body["sensitivity"] == first_node["sensitivity"]
    assert body["description"] == first_node["description"]
    assert body["row_count_approx"] == first_node["row_count_approx"]
    assert body["last_updated"] == first_node["last_updated"]
    assert sorted(body["owners"]) == effective_owner_names(first_node)
    assert {"anna", "ben"} <= set(body["owners"])

    missing = client.get("/api/datasets/does-not-exist")
    assert missing.status_code == 404
    _assert_error_shape(missing.json(), "NOT_FOUND")

    invalid_id = client.get("/api/datasets/bad$id")
    assert invalid_id.status_code == 422
    _assert_error_shape(invalid_id.json(), "VALIDATION_ERROR")


def test_get_graph_returns_all_nodes_and_edges_gzipped() -> None:
    client = TestClient(app)
    _login(client, "aud")

    res = client.get("/api/graph", headers={"Accept-Encoding": "gzip"})
    assert res.status_code == 200
    assert res.headers.get("content-encoding") == "gzip"

    body = res.json()
    assert len(body["nodes"]) == 300
    assert len(body["edges"]) == 573
    assert all({"anna", "ben"} <= set(node["owners"]) for node in body["nodes"])
    assert {"source", "target"} == set(body["edges"][0].keys())


def test_dataset_search_indexes_exist() -> None:
    with psycopg.connect(get_database_url()) as conn:
        indexes = {
            row[0]
            for row in conn.execute(
                "SELECT indexname FROM pg_indexes WHERE tablename = 'datasets'"
            ).fetchall()
        }
    assert "datasets_sensitivity_layer_idx" in indexes
    assert ("datasets_name_trgm_idx" in indexes and "datasets_description_trgm_idx" in indexes) or (
        "datasets_name_lower_idx" in indexes and "datasets_description_lower_idx" in indexes
    )


def test_dataset_impact_is_cycle_safe_and_uses_constant_queries() -> None:
    with psycopg.connect(get_database_url()) as connection:
        pair = connection.execute(
            """
            SELECT d.id, edge.target_id
            FROM datasets d
            JOIN dataset_owners owner ON owner.dataset_id = d.id
            JOIN edges edge ON edge.source_id = d.id
            WHERE owner.person_name = 'anna'
            ORDER BY d.id, edge.target_id
            LIMIT 1
            """
        ).fetchone()
        assert pair is not None
        dataset_id, downstream_id = pair
        cycle_added = connection.execute(
            """
            INSERT INTO edges (source_id, target_id) VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            RETURNING source_id
            """,
            (downstream_id, dataset_id),
        ).fetchone() is not None

        active_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
        expired_id = str(uuid.uuid4())
        pending_id = str(uuid.uuid4())
        future_expiry = datetime.now(timezone.utc) + timedelta(days=1)
        past_expiry = datetime.now(timezone.utc) - timedelta(days=1)
        connection.execute(
            """
            INSERT INTO access_requests
                (id, dataset_id, consumer_id, purpose, requested_days, granted_days, status, expires_at)
            VALUES
                (%s, %s, 'c1', 'Impact root active request purpose', 7, 3, 'approved', %s),
                (%s, %s, 'c2', 'Impact downstream active purpose', 7, 2, 'approved', %s),
                (%s, %s, 'c1', 'Impact expired request purpose', 7, 3, 'approved', %s),
                (%s, %s, 'c2', 'Impact pending request purpose', 7, NULL, 'pending', NULL)
            """,
            (
                active_ids[0], dataset_id, future_expiry,
                active_ids[1], downstream_id, future_expiry,
                expired_id, downstream_id, past_expiry,
                pending_id, dataset_id,
            ),
        )
        connection.commit()

    client = TestClient(app)
    _login(client, "anna")
    statements: list[str] = []

    class CountingConnection:
        def __init__(self, connection: psycopg.Connection) -> None:
            self.connection = connection

        def execute(self, query: str, params: object = (), **kwargs: object) -> object:
            statements.append(query)
            return self.connection.execute(query, params, **kwargs)

    def counted_db():
        with open_app_connection() as connection:
            yield CountingConnection(connection)

    app.dependency_overrides[get_db] = counted_db
    try:
        response = client.get(f"/api/datasets/{dataset_id}/impact")
    finally:
        app.dependency_overrides.pop(get_db, None)
        with psycopg.connect(get_database_url()) as connection:
            fixture_ids = [*active_ids, expired_id, pending_id]
            connection.execute(
                "UPDATE access_requests SET status = 'denied', granted_days = NULL "
                "WHERE id = ANY(%s) AND status = 'pending'",
                (fixture_ids,),
            )
            connection.execute(
                "UPDATE access_requests SET status = 'revoked' "
                "WHERE id = ANY(%s) AND status = 'approved'",
                (fixture_ids,),
            )
            if cycle_added:
                connection.execute(
                    "DELETE FROM edges WHERE source_id = %s AND target_id = %s",
                    (downstream_id, dataset_id),
                )
            connection.commit()

    assert response.status_code == 200
    body = response.json()
    assert body["dataset"]["id"] == dataset_id
    assert dataset_id not in {item["id"] for item in body["downstream"]}
    assert downstream_id in {item["id"] for item in body["downstream"]}
    assert {item["id"] for item in body["affected_requests"]} == set(active_ids)
    assert {item["consumer"] for item in body["affected_requests"]} == {
        "Consumer 1",
        "Consumer 2",
    }
    assert body["counts"] == {
        "downstream": len(body["downstream"]),
        "affected_requests": 2,
    }
    assert len(statements) == 2
    assert sum("WITH RECURSIVE" in statement.upper() for statement in statements) == 1


def test_dataset_impact_is_limited_to_owners_and_auditors() -> None:
    dataset_id = "__test_non_owned_dataset__"
    with psycopg.connect(get_database_url()) as connection:
        connection.execute(
            """
            INSERT INTO datasets
                (id, name, layer, sensitivity, description, row_count_approx, last_updated)
            VALUES (%s, 'Test Non-Owned Dataset', 'source', 'internal',
                    'Temporary dataset owned by another team', 0, CURRENT_DATE)
            ON CONFLICT (id) DO NOTHING
            """,
            (dataset_id,),
        )
        connection.execute(
            "INSERT INTO dataset_owners (dataset_id, person_name) VALUES (%s, 'other') "
            "ON CONFLICT DO NOTHING",
            (dataset_id,),
        )
        connection.commit()

    try:
        owner_client = TestClient(app)
        _login(owner_client, "anna")
        not_owned = owner_client.get(f"/api/datasets/{dataset_id}/impact")
        assert not_owned.status_code == 403

        consumer_client = TestClient(app)
        _login(consumer_client, "c1")
        forbidden = consumer_client.get(f"/api/datasets/{dataset_id}/impact")
        assert forbidden.status_code == 403

        auditor_client = TestClient(app)
        _login(auditor_client, "aud")
        allowed = auditor_client.get(f"/api/datasets/{dataset_id}/impact")
        assert allowed.status_code == 200
    finally:
        with psycopg.connect(get_database_url()) as connection:
            connection.execute("DELETE FROM datasets WHERE id = %s", (dataset_id,))
            connection.commit()
