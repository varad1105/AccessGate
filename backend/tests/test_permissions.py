from collections.abc import Iterator
import os
import uuid

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import psycopg
from psycopg.rows import dict_row
import pytest

from app.auth import AuthenticatedUser, require_role, router as auth_router
from app.config import get_database_url
from app.database import get_db
from app.errors import ApiError, register_error_handlers
from app.permissions import (
    assert_can_write,
    get_request_for_consumer_action,
    get_request_for_owner_decision,
    get_request_for_read,
)
from app.rate_limit import login_rate_limiter
from app.seed import DEMO_PASSWORD, main as seed_database


@pytest.fixture(scope="module", autouse=True)
def seeded_database() -> Iterator[None]:
    seed_database()
    yield
    with psycopg.connect(get_database_url()) as conn:
        conn.execute(
            "INSERT INTO dataset_owners (dataset_id, person_name) "
            "SELECT id, 'anna' FROM datasets ORDER BY id DESC LIMIT 1 "
            "ON CONFLICT DO NOTHING"
        )
        conn.commit()


@pytest.fixture(autouse=True)
def reset_rate_limiter() -> None:
    login_rate_limiter.reset()


@pytest.fixture()
def sample_requests() -> Iterator[dict[str, str]]:
    with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
        anna_owned = conn.execute(
            """
            SELECT dataset_id
            FROM dataset_owners
            WHERE person_name = 'anna'
            ORDER BY dataset_id
            LIMIT 1
            """
        ).fetchone()
        not_anna_owned = conn.execute(
            """
            SELECT id AS dataset_id
            FROM datasets d
            WHERE NOT EXISTS (
                SELECT 1 FROM dataset_owners o
                WHERE o.dataset_id = d.id AND o.person_name = 'anna'
            )
            ORDER BY d.id
            LIMIT 1
            """
        ).fetchone()
        if not_anna_owned is None:
            not_anna_owned = conn.execute(
                "SELECT id AS dataset_id FROM datasets ORDER BY id DESC LIMIT 1"
            ).fetchone()
            conn.execute(
                "DELETE FROM dataset_owners WHERE dataset_id = %s AND person_name = 'anna'",
                (not_anna_owned["dataset_id"],),
            )
        assert anna_owned is not None
        assert not_anna_owned is not None

        c1_request_id = str(uuid.uuid4())
        c2_request_id = str(uuid.uuid4())

        conn.execute(
            """
            INSERT INTO access_requests (id, dataset_id, consumer_id, purpose, requested_days, status)
            VALUES
                (%s, %s, 'c1', 'Analytical research purpose over 20 characters', 7, 'pending'),
                (%s, %s, 'c2', 'Compliance verification purpose over 20 characters', 14, 'pending')
            """,
            (c1_request_id, anna_owned["dataset_id"], c2_request_id, not_anna_owned["dataset_id"]),
        )
        conn.commit()

    try:
        yield {
            "c1_request_id": c1_request_id,
            "c2_request_id": c2_request_id,
            "anna_dataset_id": anna_owned["dataset_id"],
            "other_dataset_id": not_anna_owned["dataset_id"],
        }
    finally:
        with psycopg.connect(get_database_url()) as conn:
            conn.execute(
                "DELETE FROM access_requests WHERE id IN (%s, %s)",
                (c1_request_id, c2_request_id),
            )
            conn.commit()


def _seed_password() -> str:
    return os.environ.get("SEED_PASSWORD", DEMO_PASSWORD)


def _build_permission_test_app() -> FastAPI:
    test_app = FastAPI()
    register_error_handlers(test_app)
    test_app.include_router(auth_router)

    @test_app.get("/api/test/requests/{request_id}")
    def read_request(
        request_id: str,
        user: AuthenticatedUser = Depends(require_role("consumer", "owner", "auditor")),
        db: psycopg.Connection = Depends(get_db),
    ) -> dict[str, str]:
        row = get_request_for_read(db, request_id, user)
        return {"id": str(row["id"]), "consumer_id": row["consumer_id"]}

    @test_app.post("/api/test/requests/{request_id}/consumer-action")
    def consumer_action(
        request_id: str,
        user: AuthenticatedUser = Depends(require_role("consumer")),
        db: psycopg.Connection = Depends(get_db),
    ) -> dict[str, str]:
        row = get_request_for_consumer_action(db, request_id, user)
        return {"id": str(row["id"])}

    @test_app.post("/api/test/requests/{request_id}/decide")
    def decide_request(
        request_id: str,
        user: AuthenticatedUser = Depends(require_role("owner")),
        db: psycopg.Connection = Depends(get_db),
    ) -> dict[str, str]:
        row = get_request_for_owner_decision(db, request_id, user)
        return {"id": str(row["id"])}

    return test_app


def _login(client: TestClient, username: str) -> None:
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": _seed_password()},
    )
    assert response.status_code == 200


def test_consumer_cannot_probe_other_consumers_request_id(sample_requests: dict[str, str]) -> None:
    client = TestClient(_build_permission_test_app())
    _login(client, "c1")

    own_read = client.get(f"/api/test/requests/{sample_requests['c1_request_id']}")
    assert own_read.status_code == 200

    own_action = client.post(f"/api/test/requests/{sample_requests['c1_request_id']}/consumer-action")
    assert own_action.status_code == 200

    other_read = client.get(f"/api/test/requests/{sample_requests['c2_request_id']}")
    assert other_read.status_code == 404
    assert other_read.json()["code"] == "NOT_FOUND"

    other_action = client.post(f"/api/test/requests/{sample_requests['c2_request_id']}/consumer-action")
    assert other_action.status_code == 404
    assert other_action.json()["code"] == "NOT_FOUND"

    invalid_uuid = client.get("/api/test/requests/not-a-uuid")
    assert invalid_uuid.status_code == 404
    assert invalid_uuid.json()["code"] == "NOT_FOUND"


def test_owner_can_only_decide_owned_datasets(sample_requests: dict[str, str]) -> None:
    client = TestClient(_build_permission_test_app())
    _login(client, "anna")

    allowed = client.post(f"/api/test/requests/{sample_requests['c1_request_id']}/decide")
    assert allowed.status_code == 200

    not_owned = client.post(f"/api/test/requests/{sample_requests['c2_request_id']}/decide")
    assert not_owned.status_code == 403
    assert not_owned.json()["code"] == "FORBIDDEN"


def test_auditor_can_read_everything_but_write_nothing(sample_requests: dict[str, str]) -> None:
    client = TestClient(_build_permission_test_app())
    _login(client, "aud")

    read_c1 = client.get(f"/api/test/requests/{sample_requests['c1_request_id']}")
    read_c2 = client.get(f"/api/test/requests/{sample_requests['c2_request_id']}")
    assert read_c1.status_code == 200
    assert read_c2.status_code == 200

    consumer_write = client.post(
        f"/api/test/requests/{sample_requests['c1_request_id']}/consumer-action"
    )
    owner_write = client.post(f"/api/test/requests/{sample_requests['c1_request_id']}/decide")
    assert consumer_write.status_code == 403
    assert consumer_write.json()["code"] == "FORBIDDEN"
    assert owner_write.status_code == 403
    assert owner_write.json()["code"] == "FORBIDDEN"


def test_assert_can_write_rejects_auditor_directly(sample_requests: dict[str, str]) -> None:
    auditor = AuthenticatedUser(id="aud", username="aud", role="auditor", display_name="Auditor")
    with pytest.raises(ApiError) as exc_info:
        assert_can_write(auditor)
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "FORBIDDEN"

    with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
        with pytest.raises(ApiError) as read_exc:
            get_request_for_read(
                conn,
                sample_requests["c2_request_id"],
                AuthenticatedUser(id="c1", username="c1", role="consumer", display_name="Consumer 1"),
            )
        assert read_exc.value.status_code == 404
