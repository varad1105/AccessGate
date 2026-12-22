from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
import json
import os
import socket
import threading
import time

from fastapi.testclient import TestClient
import httpx
import psycopg
from psycopg.rows import dict_row
import pytest
import uvicorn

from app.config import get_database_url
from app.database import open_app_connection
import app.events as events_module
from app.expiry import expire_due_requests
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


def test_background_expiry_with_day_seconds_and_no_double_expire(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DAY_SECONDS", "5")
    anna_ds, _ = _get_dataset_ids()

    # Running app with lifespan starts the 1-second background expiry loop.
    with TestClient(app) as c1, TestClient(app) as anna:
        _login(c1, "c1")
        _login(anna, "anna")

        req = c1.post(
            "/api/requests",
            json={"dataset_id": anna_ds, "purpose": "Short-lived grant expiry test 20+ chars", "days": 1},
        ).json()
        req_id = req["id"]
        assert (
            anna.post(f"/api/requests/{req_id}/approve", json={"granted_days": 1}).status_code
            == 200
        )

        # Wait for 1 day (= 5s) + 1s poll interval for background expiry task to transition it.
        deadline = time.monotonic() + 8.0
        status = "approved"
        while time.monotonic() < deadline:
            status = c1.get(f"/api/requests/{req_id}").json()["status"]
            if status == "expired":
                break
            time.sleep(0.3)

        assert status == "expired"

        detail = c1.get(f"/api/requests/{req_id}").json()
        expired_audits = [e for e in detail["audit_log"] if e["to_state"] == "expired"]
        assert len(expired_audits) == 1
        assert expired_audits[0]["actor_label"] == "system"
        assert expired_audits[0]["actor_id"] is None
        assert expired_audits[0]["from_state"] == "approved"
        assert expired_audits[0]["granted_days"] == 1

    # Also verify concurrent expiry workers cannot double-expire the same row.
    with TestClient(app) as c1, TestClient(app) as anna:
        _login(c1, "c1")
        _login(anna, "anna")
        req2 = c1.post(
            "/api/requests",
            json={"dataset_id": anna_ds, "purpose": "Concurrent expiry worker safety test", "days": 1},
        ).json()
        req2_id = req2["id"]
        assert anna.post(f"/api/requests/{req2_id}/approve").status_code == 200

        with psycopg.connect(get_database_url()) as conn:
            conn.execute(
                "UPDATE access_requests SET expires_at = now() - interval '1 second' WHERE id = %s",
                (req2_id,),
            )
            conn.commit()

        def run_worker() -> int:
            with open_app_connection() as conn:
                return expire_due_requests(conn)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_worker)
            f2 = pool.submit(run_worker)
            counts = f1.result() + f2.result()

        assert counts == 1
        with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
            exp_rows = conn.execute(
                "SELECT id FROM audit_log WHERE request_id = %s AND to_state = 'expired'",
                (req2_id,),
            ).fetchall()
        assert len(exp_rows) == 1


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_sse_events_auth_replay_role_scoping_and_heartbeat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(events_module, "HEARTBEAT_INTERVAL_SECONDS", 0.15)
    monkeypatch.setattr(events_module, "EVENT_POLL_INTERVAL_SECONDS", 0.05)

    anna_ds, other_ds = _get_dataset_ids()
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 5.0
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started

    try:
        with (
            httpx.Client(base_url=base_url, timeout=5.0) as anon,
            httpx.Client(base_url=base_url, timeout=5.0) as c1,
            httpx.Client(base_url=base_url, timeout=5.0) as c2,
            httpx.Client(base_url=base_url, timeout=5.0) as anna,
            httpx.Client(base_url=base_url, timeout=5.0) as aud,
        ):
            unauth = anon.get("/api/events")
            assert unauth.status_code == 401
            assert unauth.json()["code"] == "UNAUTHENTICATED"

            # The server startup seed makes anna a co-owner of every dataset;
            # detach her from other_ds after startup to test owner event scoping.
            with psycopg.connect(get_database_url()) as conn:
                conn.execute(
                    "DELETE FROM dataset_owners WHERE dataset_id = %s AND person_name = 'anna'",
                    (other_ds,),
                )
                conn.commit()

            for client, username in ((c1, "c1"), (c2, "c2"), (anna, "anna"), (aud, "aud")):
                res = client.post(
                    "/api/auth/login",
                    json={"username": username, "password": _seed_password()},
                )
                assert res.status_code == 200

            with psycopg.connect(get_database_url(), row_factory=dict_row) as conn:
                row = conn.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM events").fetchone()
                baseline_event_id = int(row["max_id"])

            r1 = c1.post(
                "/api/requests",
                json={"dataset_id": anna_ds, "purpose": "SSE replay test for c1 and anna", "days": 4},
            ).json()
            r2 = c2.post(
                "/api/requests",
                json={"dataset_id": other_ds, "purpose": "SSE isolation test for c2 and other", "days": 4},
            ).json()
            assert (
                anna.post(f"/api/requests/{r1['id']}/approve", json={"granted_days": 2}).status_code
                == 200
            )

            def read_events(
                client: httpx.Client,
                last_event_id: int | None,
                expected_count: int,
                expect_heartbeat: bool = False,
            ) -> tuple[list[dict], bool]:
                collected: list[dict] = []
                saw_heartbeat = False
                headers = {} if last_event_id is None else {"Last-Event-ID": str(last_event_id)}
                with client.stream(
                    "GET",
                    "/api/events",
                    headers=headers,
                ) as stream:
                    assert stream.status_code == 200
                    for line in stream.iter_lines():
                        if line == ": heartbeat":
                            saw_heartbeat = True
                            if len(collected) >= expected_count and expect_heartbeat:
                                break
                        elif line.startswith("data: "):
                            collected.append(json.loads(line[6:]))
                            if len(collected) >= expected_count and (not expect_heartbeat or saw_heartbeat):
                                break
                return collected, saw_heartbeat

            # Consumer c1 receives events only for r1 (created + approved), plus heartbeat
            c1_events, saw_hb = read_events(c1, baseline_event_id, 2, expect_heartbeat=True)
            assert saw_hb is True
            assert [e["type"] for e in c1_events] == ["request.created", "request.approved"]
            assert all(e["request_id"] == r1["id"] for e in c1_events)

            # Last-Event-ID replay: passing first event's id only replays the second event
            replayed_c1, _ = read_events(c1, c1_events[0]["id"], 1)
            assert len(replayed_c1) == 1
            assert replayed_c1[0]["id"] == c1_events[1]["id"]
            assert replayed_c1[0]["type"] == "request.approved"

            # Owner Anna receives events for anna_ds (r1), not other_ds (r2)
            anna_events, _ = read_events(anna, baseline_event_id, 2)
            assert [e["type"] for e in anna_events] == ["request.created", "request.approved"]
            assert all(e["request_id"] == r1["id"] for e in anna_events)

            # A fresh connection without Last-Event-ID starts at the latest event
            # instead of replaying history and triggering a refetch storm.
            fresh_events, saw_fresh_hb = read_events(anna, None, 0, expect_heartbeat=True)
            assert saw_fresh_hb is True
            assert fresh_events == []

            # Auditor receives all 3 events (r1 created, r2 created, r1 approved)
            aud_events, _ = read_events(aud, baseline_event_id, 3)
            assert {e["request_id"] for e in aud_events} == {r1["id"], r2["id"]}
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
