import json
import os
from pathlib import Path
from typing import Any

import psycopg
from argon2 import PasswordHasher

from app.database import apply_migrations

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


def seed_graph(connection: psycopg.Connection, graph: dict[str, Any], password: str) -> None:
    password_hasher = PasswordHasher()
    for user_id, username, role, display_name in SEED_USERS:
        connection.execute(
            "INSERT INTO users (id, username, password_hash, role, display_name) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET username = EXCLUDED.username, "
            "password_hash = EXCLUDED.password_hash, role = EXCLUDED.role, "
            "display_name = EXCLUDED.display_name",
            (user_id, username, password_hasher.hash(password), role, display_name),
        )

    for node in graph["nodes"]:
        connection.execute(
            "INSERT INTO datasets "
            "(id, name, layer, sensitivity, description, row_count_approx, last_updated) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, layer = EXCLUDED.layer, "
            "sensitivity = EXCLUDED.sensitivity, description = EXCLUDED.description, "
            "row_count_approx = EXCLUDED.row_count_approx, last_updated = EXCLUDED.last_updated",
            (
                node["id"],
                node["name"],
                node["layer"],
                node["sensitivity"],
                node["description"],
                node["row_count_approx"],
                node["last_updated"],
            ),
        )

    connection.execute("DELETE FROM dataset_owners")
    connection.execute("DELETE FROM edges")
    for node in graph["nodes"]:
        for person_name in node["owner_team"]:
            connection.execute(
                "INSERT INTO dataset_owners (dataset_id, person_name) VALUES (%s, %s)",
                (node["id"], person_name),
            )
    for edge in graph["edges"]:
        connection.execute(
            "INSERT INTO edges (source_id, target_id) VALUES (%s, %s)",
            (edge["source"], edge["target"]),
        )


def main() -> None:
    graph = load_graph()
    password = os.environ.get("SEED_PASSWORD", DEMO_PASSWORD)
    if not password:
        raise ValueError("SEED_PASSWORD must not be empty")

    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        apply_migrations(connection)
        seed_graph(connection, graph, password)

    print(
        f"Seeded {len(SEED_USERS)} users, {len(graph['nodes'])} datasets, "
        f"{len(graph['edges'])} edges"
    )


if __name__ == "__main__":
    main()
