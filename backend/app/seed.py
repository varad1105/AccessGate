import json
import logging
import os
import time
from pathlib import Path
from typing import Any

import psycopg
from argon2 import PasswordHasher

from app.database import apply_migrations

logger = logging.getLogger("uvicorn.error")
SEED_LOCK_KEY = 735014221

GRAPH_FILE = Path(__file__).resolve().parent.parent / "data" / "graph.json"
EXPECTED_NODE_COUNT = 300
EXPECTED_EDGE_COUNT = 573
ALLOWED_SENSITIVITIES = {"public", "internal", "personal", "restricted"}
DEMO_PASSWORD = "AccessGateDemo123!"
SEED_USERS = (
    ("c1", "c1", "consumer", "Consumer 1"),
    ("c2", "c2", "consumer", "Consumer 2"),
    ("anna", "anna", "owner", "Anna"),
    ("ben", "ben", "owner", "Ben"),
    ("aud", "aud", "auditor", "Auditor"),
)
# Only anna and ben have owner login accounts, so every dataset must include
# them as owners; otherwise requests for datasets owned only by fixture names
# (iris, cleo, ...) would never appear in any usable owner's inbox.
DEMO_OWNER_IDS = ("anna", "ben")


def validate_graph(graph: Any) -> None:
    if not isinstance(graph, dict):
        raise ValueError("graph.json must contain an object")
    if not isinstance(graph.get("nodes"), list) or not isinstance(graph.get("edges"), list):
        raise ValueError("graph.json must contain nodes and edges arrays")
    if len(graph["nodes"]) != EXPECTED_NODE_COUNT:
        raise ValueError(f"graph.json must contain {EXPECTED_NODE_COUNT} nodes")
    if len(graph["edges"]) != EXPECTED_EDGE_COUNT:
        raise ValueError(f"graph.json must contain {EXPECTED_EDGE_COUNT} edges")

    node_ids = [node.get("id") for node in graph["nodes"] if isinstance(node, dict)]
    if len(node_ids) != len(graph["nodes"]) or len(set(node_ids)) != len(node_ids):
        raise ValueError("graph.json node ids must be present and unique")

    for node in graph["nodes"]:
        if node.get("sensitivity") not in ALLOWED_SENSITIVITIES:
            raise ValueError(f"unsupported sensitivity for dataset {node['id']}")
        if not isinstance(node.get("owner_team"), list) or len(node["owner_team"]) != 2:
            raise ValueError(f"dataset {node['id']} must have exactly two owners")

    known_ids = set(node_ids)
    for edge in graph["edges"]:
        if not isinstance(edge, dict) or edge.get("source") not in known_ids or edge.get("target") not in known_ids:
            raise ValueError("graph.json contains an edge endpoint that does not exist")


def load_graph() -> dict[str, Any]:
    graph = json.loads(GRAPH_FILE.read_text(encoding="utf-8"))
    validate_graph(graph)
    return graph


def _executemany(connection: psycopg.Connection, query: str, params: list[tuple[Any, ...]]) -> None:
    with connection.cursor() as cursor:
        cursor.executemany(query, params)


def effective_owner_names(node: dict[str, Any]) -> list[str]:
    return sorted(set(node["owner_team"]) | set(DEMO_OWNER_IDS))


def seed_graph(connection: psycopg.Connection, graph: dict[str, Any], password: str) -> None:
    # All demo accounts share SEED_PASSWORD; hash once and batch writes to keep startup fast.
    password_hash = PasswordHasher().hash(password)
    _executemany(
        connection,
        "INSERT INTO users (id, username, password_hash, role, display_name) "
        "VALUES (%s, %s, %s, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET username = EXCLUDED.username, "
        "password_hash = EXCLUDED.password_hash, role = EXCLUDED.role, "
        "display_name = EXCLUDED.display_name",
        [
            (user_id, username, password_hash, role, display_name)
            for user_id, username, role, display_name in SEED_USERS
        ],
    )

    _executemany(
        connection,
        "INSERT INTO datasets "
        "(id, name, layer, sensitivity, description, row_count_approx, last_updated) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, layer = EXCLUDED.layer, "
        "sensitivity = EXCLUDED.sensitivity, description = EXCLUDED.description, "
        "row_count_approx = EXCLUDED.row_count_approx, last_updated = EXCLUDED.last_updated",
        [
            (
                node["id"],
                node["name"],
                node["layer"],
                node["sensitivity"],
                node["description"],
                node["row_count_approx"],
                node["last_updated"],
            )
            for node in graph["nodes"]
        ],
    )

    connection.execute("DELETE FROM dataset_owners")
    connection.execute("DELETE FROM edges")
    _executemany(
        connection,
        "INSERT INTO dataset_owners (dataset_id, person_name) VALUES (%s, %s)",
        [
            (node["id"], person_name)
            for node in graph["nodes"]
            for person_name in effective_owner_names(node)
        ],
    )
    _executemany(
        connection,
        "INSERT INTO edges (source_id, target_id) VALUES (%s, %s)",
        [(edge["source"], edge["target"]) for edge in graph["edges"]],
    )


def main() -> None:
    started_at = time.perf_counter()
    logger.info("[startup] database initialization started")
    graph_started_at = time.perf_counter()
    graph = load_graph()
    logger.info(
        "[startup] graph loaded and validated in %.3fs",
        time.perf_counter() - graph_started_at,
    )
    password = os.environ.get("SEED_PASSWORD", DEMO_PASSWORD)
    if not password:
        raise ValueError("SEED_PASSWORD must not be empty")

    connect_started_at = time.perf_counter()
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        # Serialize bootstrap when multiple instances start against the same database.
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (SEED_LOCK_KEY,))
        logger.info(
            "[startup] database connected in %.3fs",
            time.perf_counter() - connect_started_at,
        )

        migrations_started_at = time.perf_counter()
        apply_migrations(connection)
        logger.info(
            "[startup] migrations checked/applied in %.3fs",
            time.perf_counter() - migrations_started_at,
        )

        seed_started_at = time.perf_counter()
        seed_graph(connection, graph, password)
        logger.info(
            "[startup] seed data upserted in %.3fs",
            time.perf_counter() - seed_started_at,
        )

    logger.info(
        "[startup] database initialization finished in %.3fs",
        time.perf_counter() - started_at,
    )
    print(
        f"Seeded {len(SEED_USERS)} users, {len(graph['nodes'])} datasets, "
        f"{len(graph['edges'])} edges"
    )


if __name__ == "__main__":
    main()
