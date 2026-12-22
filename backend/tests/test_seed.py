from copy import deepcopy

import pytest

from app.seed import DEMO_OWNER_IDS, effective_owner_names, load_graph, validate_graph


def test_graph_has_expected_counts_and_complete_edges() -> None:
    graph = load_graph()
    node_ids = {node["id"] for node in graph["nodes"]}

    assert len(graph["nodes"]) == 300
    assert len(graph["edges"]) == 573
    assert all(len(node["owner_team"]) == 2 for node in graph["nodes"])
    assert all(
        edge["source"] in node_ids and edge["target"] in node_ids
        for edge in graph["edges"]
    )


def test_every_dataset_includes_demo_owner_accounts() -> None:
    graph = load_graph()
    for node in graph["nodes"]:
        owners = effective_owner_names(node)
        assert set(DEMO_OWNER_IDS) <= set(owners)
        assert set(node["owner_team"]) <= set(owners)
        assert owners == sorted(set(owners))


def test_graph_rejects_missing_edge_endpoint() -> None:
    graph = deepcopy(load_graph())
    graph["edges"][0]["source"] = "missing-node"

    with pytest.raises(ValueError, match="edge endpoint"):
        validate_graph(graph)
