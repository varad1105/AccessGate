import json
import os
from pathlib import Path

import psycopg

GRAPH_FILE = Path(__file__).resolve().parent.parent / "data" / "graph.json"


def main() -> None:
    graph = json.loads(GRAPH_FILE.read_text(encoding="utf-8"))
    if not isinstance(graph.get("nodes"), list) or not isinstance(graph.get("edges"), list):
        raise ValueError("graph.json must contain nodes and edges arrays")

    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS graph_snapshot "
            "(id smallint PRIMARY KEY CHECK (id = 1), graph jsonb NOT NULL)"
        )
        connection.execute(
            "INSERT INTO graph_snapshot (id, graph) VALUES (1, %s) "
            "ON CONFLICT (id) DO UPDATE SET graph = EXCLUDED.graph",
            (json.dumps(graph),),
        )

    print(f"Seeded graph snapshot: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges")


if __name__ == "__main__":
    main()
