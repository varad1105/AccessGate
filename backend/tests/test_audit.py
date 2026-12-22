from collections.abc import Iterator
import csv
import io
import os

from fastapi.testclient import TestClient
import psycopg
from psycopg.rows import dict_row
import pytest

from app.audit import sanitize_csv_cell
from app.config import get_database_url
from app.database import open_app_connection
from app.main import app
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
def cleanup_active_requests() -> Iterator[None]:
    login_rate_limiter.reset()
    with psycopg.connect(get_database_url()) as conn:
        conn.execute(
            "UPDATE access_requests SET status = 'denied', granted_days = NULL WHERE status = 'pending'"
        )
        conn.execute("UPDATE access_requests SET status = 'revoked' WHERE status = 'approved'")
        conn.commit()
    yield
    with psycopg.connect(get_database_url()) as conn:
        conn.execute(
            "UPDATE access_requests SET status = 'denied', granted_days = NULL WHERE status = 'pending'"
        )
        conn.execute("UPDATE access_requests SET status = 'revoked' WHERE status = 'approved'")
        conn.commit()


def _seed_password() -> str:
    return os.environ.get("SEED_PASSWORD", DEMO_PASSWORD)


def _login(client: TestClient, username: str) -> None:
    res = client.post(
        "/api/auth/login",
        json={"username": username, "password": _seed_password()},
    )
    assert res.status_code == 200


def _get_dataset_ids() -> tuple[str, str]:
    with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
        anna_ds = conn.execute(
            "SELECT dataset_id FROM dataset_owners WHERE person_name = 'anna' ORDER BY dataset_id LIMIT 1"
        ).fetchone()
        other_ds = conn.execute(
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
        if other_ds is None:
            other_ds = conn.execute(
                "SELECT id AS dataset_id FROM datasets ORDER BY id DESC LIMIT 1"
            ).fetchone()
            conn.execute(
                "DELETE FROM dataset_owners WHERE dataset_id = %s AND person_name = 'anna'",
                (other_ds["dataset_id"],),
            )
    assert anna_ds is not None and other_ds is not None
    return anna_ds["dataset_id"], other_ds["dataset_id"]


def test_audit_log_is_immutable_and_app_user_has_insert_select_only() -> None:
    # Even owner/superuser cannot UPDATE, DELETE, or TRUNCATE audit_log due to triggers.
    with psycopg.connect(get_database_url()) as conn:
        with pytest.raises(psycopg.Error, match="audit_log is append-only"):
            conn.execute("UPDATE audit_log SET reason = 'tampered'")
        conn.rollback()

        with pytest.raises(psycopg.Error, match="audit_log is append-only"):
            conn.execute("DELETE FROM audit_log")
        conn.rollback()

        with pytest.raises(psycopg.Error, match="audit_log is append-only"):
            conn.execute("TRUNCATE TABLE audit_log")
        conn.rollback()

    # Runtime connection uses restricted role app_user with only SELECT and INSERT on audit_log.
    with open_app_connection() as app_conn:
        role_row = app_conn.execute("SELECT current_user AS role_name").fetchone()
        assert role_row["role_name"] == "app_user"

        priv_row = app_conn.execute(
            """
            SELECT
                has_table_privilege('app_user', 'audit_log', 'SELECT') AS can_select,
                has_table_privilege('app_user', 'audit_log', 'INSERT') AS can_insert,
                has_table_privilege('app_user', 'audit_log', 'UPDATE') AS can_update,
                has_table_privilege('app_user', 'audit_log', 'DELETE') AS can_delete,
                has_table_privilege('app_user', 'audit_log', 'TRUNCATE') AS can_truncate
            """
        ).fetchone()
        assert priv_row == {
            "can_select": True,
            "can_insert": True,
            "can_update": False,
            "can_delete": False,
            "can_truncate": False,
        }

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute("UPDATE audit_log SET reason = 'tampered'")
        app_conn.rollback()

        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app_conn.execute("DELETE FROM audit_log")
        app_conn.rollback()


def test_audit_visibility_filters_and_csv_formula_protection() -> None:
    anna_ds, other_ds = _get_dataset_ids()
    c1 = TestClient(app)
    c2 = TestClient(app)
    anna = TestClient(app)
    aud = TestClient(app)
    _login(c1, "c1")
    _login(c2, "c2")
    _login(anna, "anna")
    _login(aud, "aud")

    r1 = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds, "purpose": "Audit test purpose for c1 over 20 chars", "days": 5},
    ).json()
    r2 = c2.post(
        "/api/requests",
        json={"dataset_id": other_ds, "purpose": "Audit test purpose for c2 over 20 chars", "days": 9},
    ).json()

    tricky_reason = '=SUM(1,2) "quoted" cell'
    assert (
        anna.post(
            f"/api/requests/{r1['id']}/approve",
            json={"granted_days": 3, "reason": tricky_reason},
        ).status_code
        == 200
    )

    # Consumer sees only own request rows
    c1_audit = c1.get("/api/audit", params={"request_id": r1["id"]}).json()
    assert c1_audit["total"] == 2
    assert all(item["consumer_id"] == "c1" for item in c1_audit["items"])
    assert c1.get("/api/audit", params={"request_id": r2["id"]}).json()["total"] == 0

    # Owner Anna sees rows for datasets she owns, not other_ds
    anna_audit = anna.get("/api/audit", params={"request_id": r1["id"]}).json()
    assert anna_audit["total"] == 2
    assert anna.get("/api/audit", params={"request_id": r2["id"]}).json()["total"] == 0

    # Auditor sees everything and can filter by actor, state, dataset, from/to, request_id
    aud_all = aud.get(
        "/api/audit",
        params={"actor": "anna", "state": "approved", "dataset": anna_ds, "request_id": r1["id"]},
    ).json()
    assert aud_all["total"] == 1
    row = aud_all["items"][0]
    assert row["requested_days"] == 5
    assert row["granted_days"] == 3
    assert row["reason"] == tricky_reason

    from_state_filtered = aud.get(
        "/api/audit",
        params={"from_state": "pending", "to_state": "approved", "request_id": r1["id"]},
    )
    assert from_state_filtered.status_code == 200
    assert from_state_filtered.json()["total"] == 1
    created_state_filtered = aud.get(
        "/api/audit",
        params={"from_state": "created", "to_state": "pending", "request_id": r1["id"]},
    )
    assert created_state_filtered.status_code == 200
    assert created_state_filtered.json()["total"] == 1

    # Invalid filter params -> 422
    assert aud.get("/api/audit", params={"state": "invalid"}).status_code == 422
    assert aud.get("/api/audit", params={"request_id": "not-a-uuid"}).status_code == 422
    assert (
        aud.get(
            "/api/audit",
            params={"from": "2026-12-10T00:00:00Z", "to": "2026-12-01T00:00:00Z"},
        ).status_code
        == 422
    )

    # CSV export with same filters, quote escaping, and formula protection
    assert sanitize_csv_cell("=1+1") == "'=1+1"
    assert sanitize_csv_cell("+cmd") == "'+cmd"
    assert sanitize_csv_cell("-2+3") == "'-2+3"
    assert sanitize_csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert sanitize_csv_cell("normal") == "normal"

    csv_res = aud.get("/api/audit.csv", params={"request_id": r1["id"]})
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert 'filename="audit.csv"' in csv_res.headers["content-disposition"]

    parsed_rows = list(csv.DictReader(io.StringIO(csv_res.text)))
    assert len(parsed_rows) == 2
    approved_csv = next(r for r in parsed_rows if r["to_state"] == "approved")
    assert approved_csv["reason"] == f"'{tricky_reason}"
    assert approved_csv["requested_days"] == "5"
    assert approved_csv["granted_days"] == "3"
