from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os
import uuid

from fastapi.testclient import TestClient
import psycopg
from psycopg.rows import dict_row
import pytest

from app.config import get_database_url
from app.main import app
from app.rate_limit import login_rate_limiter
from app.requests import ALLOWED_TRANSITIONS, validate_transition
from app.errors import ApiError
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
def clean_requests_and_rate_limiter() -> Iterator[None]:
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


def _assert_error_shape(payload: dict, expected_code: str) -> None:
    assert set(payload.keys()) == {"code", "message", "details"}
    assert payload["code"] == expected_code
    assert isinstance(payload["message"], str) and payload["message"]


def _get_dataset_ids() -> tuple[str, str, str]:
    with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
        anna_rows = conn.execute(
            """
            SELECT dataset_id
            FROM dataset_owners
            WHERE person_name = 'anna'
            ORDER BY dataset_id
            LIMIT 2
            """
        ).fetchall()
        other_row = conn.execute(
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
        if other_row is None:
            # Every seeded dataset is co-owned by anna; detach her from one
            # dataset to exercise the non-owner authorization path.
            other_row = conn.execute(
                "SELECT id AS dataset_id FROM datasets ORDER BY id DESC LIMIT 1"
            ).fetchone()
            conn.execute(
                "DELETE FROM dataset_owners WHERE dataset_id = %s AND person_name = 'anna'",
                (other_row["dataset_id"],),
            )
    assert len(anna_rows) == 2
    assert other_row is not None
    return anna_rows[0]["dataset_id"], anna_rows[1]["dataset_id"], other_row["dataset_id"]


def test_create_request_validation_duplicate_and_roles() -> None:
    anna_ds1, _, _ = _get_dataset_ids()
    c1 = TestClient(app)
    _login(c1, "c1")

    # Validation: purpose < 20 chars after trim, days outside 1..90
    short_purpose = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "   too short   ", "days": 5},
    )
    assert short_purpose.status_code == 422
    _assert_error_shape(short_purpose.json(), "VALIDATION_ERROR")

    bad_days = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Valid purpose longer than 20 chars", "days": 91},
    )
    assert bad_days.status_code == 422
    _assert_error_shape(bad_days.json(), "VALIDATION_ERROR")

    missing_ds = c1.post(
        "/api/requests",
        json={"dataset_id": "no-such-dataset", "purpose": "Valid purpose longer than 20 chars", "days": 10},
    )
    assert missing_ds.status_code == 404
    _assert_error_shape(missing_ds.json(), "NOT_FOUND")

    created = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "  Monthly reporting over 20 chars  ", "days": 10},
    )
    assert created.status_code == 201
    created_body = created.json()
    assert created_body["status"] == "pending"
    assert created_body["purpose"] == "Monthly reporting over 20 chars"
    assert created_body["requested_days"] == 10
    assert created_body["granted_days"] is None

    # Duplicate active (pending) request for same consumer & dataset -> 409 DUPLICATE
    dup = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Duplicate request over 20 chars", "days": 5},
    )
    assert dup.status_code == 409
    _assert_error_shape(dup.json(), "DUPLICATE")

    # Different consumer can still request the same dataset
    c2 = TestClient(app)
    _login(c2, "c2")
    c2_created = c2.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Consumer 2 analysis over 20 chars", "days": 5},
    )
    assert c2_created.status_code == 201

    # Owner and auditor cannot create requests
    for non_consumer in ("anna", "aud"):
        client = TestClient(app)
        _login(client, non_consumer)
        forbidden = client.post(
            "/api/requests",
            json={"dataset_id": anna_ds1, "purpose": "Non-consumer purpose over 20 chars", "days": 5},
        )
        assert forbidden.status_code == 403
        _assert_error_shape(forbidden.json(), "FORBIDDEN")


def test_list_and_get_request_visibility_and_filters() -> None:
    anna_ds1, _, other_ds = _get_dataset_ids()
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
        json={"dataset_id": anna_ds1, "purpose": "Consumer 1 research over 20 chars", "days": 7},
    ).json()
    r2 = c2.post(
        "/api/requests",
        json={"dataset_id": other_ds, "purpose": "Consumer 2 research over 20 chars", "days": 14},
    ).json()

    # Consumer 1 sees only own
    c1_list = c1.get("/api/requests", params={"page_size": 100}).json()
    c1_ids = [item["id"] for item in c1_list["items"]]
    assert r1["id"] in c1_ids
    assert r2["id"] not in c1_ids
    assert all(item["consumer_id"] == "c1" for item in c1_list["items"])
    assert c1.get(f"/api/requests/{r2['id']}").status_code == 404

    # Owner Anna sees only requests for datasets she owns (r1, not r2)
    anna_list = anna.get("/api/requests", params={"status": "pending", "page_size": 100}).json()
    anna_ids = [item["id"] for item in anna_list["items"]]
    assert r1["id"] in anna_ids
    assert r2["id"] not in anna_ids
    assert anna.get(f"/api/requests/{r2['id']}").status_code == 404

    # Auditor sees all
    aud_list = aud.get("/api/requests", params={"page_size": 100}).json()
    aud_ids = [item["id"] for item in aud_list["items"]]
    assert r1["id"] in aud_ids
    assert r2["id"] in aud_ids
    assert aud.get(f"/api/requests/{r1['id']}").status_code == 200
    assert aud.get(f"/api/requests/{r2['id']}").status_code == 200

    # Invalid status param returns 422
    bad_status = aud.get("/api/requests", params={"status": "bogus"})
    assert bad_status.status_code == 422
    _assert_error_shape(bad_status.json(), "VALIDATION_ERROR")


def test_approve_uses_day_seconds_and_records_audit_and_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DAY_SECONDS", "5")
    anna_ds1, _, other_ds = _get_dataset_ids()

    c1 = TestClient(app)
    anna = TestClient(app)
    _login(c1, "c1")
    _login(anna, "anna")

    created = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Needs temporary dataset access for ML", "days": 6},
    ).json()
    req_id = created["id"]

    # Granted days > requested_days -> 422
    too_many_days = anna.post(f"/api/requests/{req_id}/approve", json={"granted_days": 7})
    assert too_many_days.status_code == 422
    _assert_error_shape(too_many_days.json(), "VALIDATION_ERROR")

    # Approve for 3 days -> 3 * 5 = 15 seconds expiry
    approved = anna.post(
        f"/api/requests/{req_id}/approve",
        json={"granted_days": 3, "reason": "Approved for 3 days"},
    )
    assert approved.status_code == 200
    body = approved.json()
    assert body["status"] == "approved"
    assert body["granted_days"] == 3
    assert body["decided_by"] == "anna"
    assert body["decided_by_name"] == "Anna"
    assert body["version"] == 2

    decided_at = datetime.fromisoformat(body["decided_at"])
    expires_at = datetime.fromisoformat(body["expires_at"])
    assert abs((expires_at - decided_at).total_seconds() - 15.0) < 2.0

    # Duplicate active request is still blocked while approved
    dup_approved = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Trying to request again while active", "days": 2},
    )
    assert dup_approved.status_code == 409
    _assert_error_shape(dup_approved.json(), "DUPLICATE")

    # Detail includes audit_log transitions
    detail = c1.get(f"/api/requests/{req_id}").json()
    assert [(e["from_state"], e["to_state"]) for e in detail["audit_log"]] == [
        (None, "pending"),
        ("pending", "approved"),
    ]

    # Events recorded for consumer, owners, auditor
    with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
        event_rows = conn.execute(
            "SELECT user_id, type FROM events WHERE request_id = %s ORDER BY id",
            (req_id,),
        ).fetchall()
    assert any(r["user_id"] == "c1" and r["type"] == "request.approved" for r in event_rows)
    assert any(r["user_id"] == "anna" and r["type"] == "request.approved" for r in event_rows)
    assert any(r["user_id"] == "aud" and r["type"] == "request.approved" for r in event_rows)

    # Anna cannot approve a dataset she does not own
    c2 = TestClient(app)
    _login(c2, "c2")
    other_req = c2.post(
        "/api/requests",
        json={"dataset_id": other_ds, "purpose": "Dataset owned by another team", "days": 5},
    ).json()
    forbidden = anna.post(f"/api/requests/{other_req['id']}/approve")
    assert forbidden.status_code == 403
    _assert_error_shape(forbidden.json(), "FORBIDDEN")


def test_concurrent_approve_vs_deny_returns_already_decided_with_details() -> None:
    anna_ds1, _, _ = _get_dataset_ids()
    c1 = TestClient(app)
    anna = TestClient(app)
    ben = TestClient(app)
    _login(c1, "c1")
    _login(anna, "anna")
    _login(ben, "ben")

    req = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Concurrent decision race condition test", "days": 5},
    ).json()
    req_id = req["id"]

    def anna_approve():
        return anna.post(
            f"/api/requests/{req_id}/approve",
            json={"reason": "Anna approved first"},
        )

    def ben_deny():
        return ben.post(
            f"/api/requests/{req_id}/deny",
            json={"reason": "Ben denied first"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(anna_approve)
        f2 = pool.submit(ben_deny)
        res1, res2 = f1.result(), f2.result()

    statuses = sorted([res1.status_code, res2.status_code])
    assert statuses == [200, 409]

    loser = res1 if res1.status_code == 409 else res2
    loser_body = loser.json()
    _assert_error_shape(loser_body, "ALREADY_DECIDED")
    details = loser_body["details"]
    assert set(details.keys()) == {"status", "decided_by_name", "decided_at", "granted_days", "reason"}
    assert details["status"] in {"approved", "denied"}
    assert details["decided_by_name"] in {"Anna", "Ben"}


def test_deny_revoke_transition_table_and_re_request_after_terminal_state() -> None:
    anna_ds1, anna_ds2, _ = _get_dataset_ids()
    c1 = TestClient(app)
    anna = TestClient(app)
    _login(c1, "c1")
    _login(anna, "anna")

    # Central transition table checks
    assert ALLOWED_TRANSITIONS["pending"] == ("approved", "denied")
    assert ALLOWED_TRANSITIONS["approved"] == ("revoked", "expired")
    with pytest.raises(ApiError) as exc:
        validate_transition("denied", "approved")
    assert exc.value.status_code == 409
    assert exc.value.code == "INVALID_TRANSITION"

    # Deny requires reason
    req1 = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Request to be denied and re-requested", "days": 4},
    ).json()
    no_reason_deny = anna.post(f"/api/requests/{req1['id']}/deny", json={"reason": "   "})
    assert no_reason_deny.status_code == 422
    _assert_error_shape(no_reason_deny.json(), "VALIDATION_ERROR")

    # Cannot revoke pending request -> 409 INVALID_TRANSITION
    revoke_pending = anna.post(f"/api/requests/{req1['id']}/revoke", json={"reason": "Not approved yet"})
    assert revoke_pending.status_code == 409
    _assert_error_shape(revoke_pending.json(), "INVALID_TRANSITION")

    denied = anna.post(f"/api/requests/{req1['id']}/deny", json={"reason": "Insufficient business case"})
    assert denied.status_code == 200
    assert denied.json()["status"] == "denied"
    assert denied.json()["granted_days"] is None

    # After denial, consumer may submit a new request for the same dataset
    req2 = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Updated justification over 20 characters", "days": 4},
    )
    assert req2.status_code == 201
    req2_id = req2.json()["id"]

    # Approve with default granted_days = requested_days, then revoke with reason
    approved = anna.post(f"/api/requests/{req2_id}/approve")
    assert approved.status_code == 200
    assert approved.json()["granted_days"] == 4

    no_reason_revoke = anna.post(f"/api/requests/{req2_id}/revoke", json={"reason": ""})
    assert no_reason_revoke.status_code == 422

    revoked = anna.post(f"/api/requests/{req2_id}/revoke", json={"reason": "Project ended early"})
    assert revoked.status_code == 200
    assert revoked.json()["status"] == "revoked"
    assert revoked.json()["granted_days"] == 4

    # Cannot revoke twice -> 409 INVALID_TRANSITION
    revoke_again = anna.post(f"/api/requests/{req2_id}/revoke", json={"reason": "Second revoke"})
    assert revoke_again.status_code == 409
    _assert_error_shape(revoke_again.json(), "INVALID_TRANSITION")

    # Approve/deny on already revoked request -> 409 ALREADY_DECIDED
    approve_revoked = anna.post(f"/api/requests/{req2_id}/approve")
    assert approve_revoked.status_code == 409
    _assert_error_shape(approve_revoked.json(), "ALREADY_DECIDED")
    assert approve_revoked.json()["details"]["status"] == "revoked"


def test_bulk_decision_isolates_transactions_and_clamps_granted_days() -> None:
    anna_ds1, anna_ds2, other_ds = _get_dataset_ids()
    c1 = TestClient(app)
    c2 = TestClient(app)
    anna = TestClient(app)
    _login(c1, "c1")
    _login(c2, "c2")
    _login(anna, "anna")

    r_short = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Short duration request over 20 chars", "days": 5},
    ).json()
    r_long = c1.post(
        "/api/requests",
        json={"dataset_id": anna_ds2, "purpose": "Long duration request over 20 chars", "days": 20},
    ).json()
    r_already = c2.post(
        "/api/requests",
        json={"dataset_id": anna_ds1, "purpose": "Already decided request over 20 chars", "days": 8},
    ).json()
    r_other = c2.post(
        "/api/requests",
        json={"dataset_id": other_ds, "purpose": "Other owner dataset request over 20 chars", "days": 8},
    ).json()
    missing_id = str(uuid.uuid4())

    assert anna.post(f"/api/requests/{r_already['id']}/deny", json={"reason": "No longer needed"}).status_code == 200

    # Max 50 ids enforced with 422
    too_many = anna.post(
        "/api/requests/bulk-decision",
        json={"ids": [r_short["id"]] * 51, "action": "approve"},
    )
    assert too_many.status_code == 422
    _assert_error_shape(too_many.json(), "VALIDATION_ERROR")

    # Deny without reason -> 422
    bulk_deny_no_reason = anna.post(
        "/api/requests/bulk-decision",
        json={"ids": [r_short["id"]], "action": "deny", "reason": "  "},
    )
    assert bulk_deny_no_reason.status_code == 422

    # Mixed batch: valid items succeed and commit even when invalid items fail
    bulk = anna.post(
        "/api/requests/bulk-decision",
        json={
            "ids": [r_short["id"], r_already["id"], r_other["id"], missing_id, r_long["id"]],
            "action": "approve",
            "granted_days": 10,
            "reason": "Batch approval",
        },
    )
    assert bulk.status_code == 200
    results = bulk.json()
    assert len(results) == 5

    assert results[0] == {
        "id": r_short["id"],
        "ok": True,
        "status": "approved",
        "granted_days": 5,  # min(10, 5)
        "error": None,
    }
    assert results[1]["ok"] is False
    assert results[1]["error"]["code"] == "ALREADY_DECIDED"
    assert results[2]["ok"] is False
    assert results[2]["error"]["code"] == "FORBIDDEN"
    assert results[3]["ok"] is False
    assert results[3]["error"]["code"] == "NOT_FOUND"
    assert results[4] == {
        "id": r_long["id"],
        "ok": True,
        "status": "approved",
        "granted_days": 10,  # min(10, 20)
        "error": None,
    }

    # Verify committed states in DB
    assert c1.get(f"/api/requests/{r_short['id']}").json()["status"] == "approved"
    assert c1.get(f"/api/requests/{r_long['id']}").json()["status"] == "approved"
