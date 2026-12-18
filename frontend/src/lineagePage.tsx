import { useEffect, useMemo, useRef, useState } from "react";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowRight, ArrowUp, Search, X } from "lucide-react";
import { useSearchParams } from "react-router-dom";

import { useAuth } from "./auth/AuthProvider";
import { EmptyState, ErrorState, LoadingSkeleton } from "./components/feedback";
import { apiRequest } from "./lib/api";

const layers = ["source", "raw", "clean", "joined", "mart", "export"];

interface GraphNode {
  id: string;
  name: string;
  layer: string;
  sensitivity: string;
  owners: string[];
}

interface GraphEdge {
  source: string;
  target: string;
}

interface DataGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
}

interface ImpactResult {
  dataset: GraphNode & { description: string; row_count_approx: number; last_updated: string };
  downstream: Array<{ id: string; name: string; layer: string; sensitivity: string; depth: number }>;
  affected_requests: Array<{ id: string; dataset_id: string; consumer: string; granted_days: number; expires_at: string }>;
  counts: { downstream: number; affected_requests: number };
}

interface Adjacency {
  upstream: Map<string, Set<string>>;
  downstream: Map<string, Set<string>>;
  nodesById: Map<string, GraphNode>;
}

function makeStressGraph(source: DataGraph, targetCount: number): DataGraph {
  if (source.nodes.length === 0 || targetCount <= 0) return { nodes: [], edges: [] };
  const nodes: GraphNode[] = [];
  const edges: GraphEdge[] = [];
  const groupCount = Math.ceil(targetCount / source.nodes.length);

  for (let group = 0; group < groupCount && nodes.length < targetCount; group += 1) {
    // Map every source node before the node cap is applied, so edge remapping
    // is not truncated by the cap. Edges are added only when both endpoints
    // were actually added to this group, keeping the stress graph consistent.
    const idMap = new Map(
      source.nodes.map((node) => [node.id, group === 0 ? node.id : `stress-${group}-${node.id}`]),
    );
    const included = new Set<string>();
    for (const node of source.nodes) {
      if (nodes.length >= targetCount) break;
      included.add(node.id);
      nodes.push(group === 0 ? { ...node } : { ...node, id: idMap.get(node.id)! });
    }
    for (const edge of source.edges) {
      if (!included.has(edge.source) || !included.has(edge.target)) continue;
      edges.push({ source: idMap.get(edge.source)!, target: idMap.get(edge.target)! });
    }
  }

  return { nodes, edges };
}

function buildAdjacency(graph: DataGraph): Adjacency {
  const upstream = new Map<string, Set<string>>();
  const downstream = new Map<string, Set<string>>();
  const nodesById = new Map(graph.nodes.map((node) => [node.id, node]));

  for (const node of graph.nodes) {
    upstream.set(node.id, new Set());
    downstream.set(node.id, new Set());
  }
  for (const edge of graph.edges) {
    downstream.get(edge.source)?.add(edge.target);
    upstream.get(edge.target)?.add(edge.source);
  }

  return { upstream, downstream, nodesById };
}

function traverse(start: string, adjacency: Map<string, Set<string>>): Set<string> {
  const visited = new Set<string>();
  const queue = [...(adjacency.get(start) ?? [])];

  while (queue.length) {
    const nodeId = queue.shift()!;
    if (visited.has(nodeId)) continue;
    visited.add(nodeId);
    queue.push(...(adjacency.get(nodeId) ?? []));
  }
  return visited;
}

function positionsFor(graph: DataGraph): Map<string, { x: number; y: number }> {
  const byLayer = new Map<string, GraphNode[]>();
  for (const layer of layers) byLayer.set(layer, []);
  for (const node of graph.nodes) (byLayer.get(node.layer) ?? byLayer.get("source")!).push(node);

  const positions = new Map<string, { x: number; y: number }>();
  for (const [layerIndex, layer] of layers.entries()) {
    const layerNodes = byLayer.get(layer) ?? [];
    layerNodes.sort((left, right) => left.id.localeCompare(right.id));
    layerNodes.forEach((node, rowIndex) => {
      positions.set(node.id, {
        x: 120 + layerIndex * 245,
        y: 80 + rowIndex * 68,
      });
    });
  }
  return positions;
}

function useLineageGraph(stressMode: boolean) {
  const query = useQuery({
    queryKey: ["graph"],
    queryFn: () => apiRequest<DataGraph>("/api/graph"),
  });
  const graph = useMemo(() => {
    if (!query.data) return null;
    return stressMode ? makeStressGraph(query.data, 1000) : query.data;
  }, [query.data, stressMode]);
  const adjacency = useMemo(() => graph ? buildAdjacency(graph) : null, [graph]);
  const positions = useMemo(() => graph ? positionsFor(graph) : null, [graph]);
  return { query, graph, adjacency, positions };
}

export function CytoscapeLineagePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const stressMode = searchParams.get("stress") === "1000";
  const { user } = useAuth();
  const { query, graph, adjacency, positions } = useLineageGraph(stressMode);
  const queryClient = useQueryClient();
  const graphElement = useRef<HTMLDivElement>(null);
  const cyRef = useRef<Core | null>(null);
  const searchParamsRef = useRef(searchParams);
  const setSearchParamsRef = useRef(setSearchParams);
  searchParamsRef.current = searchParams;
  setSearchParamsRef.current = setSearchParams;
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [rendered, setRendered] = useState(false);
  const [searchMessage, setSearchMessage] = useState("");
  const nodeId = searchParams.get("node");
  const selectedNode = nodeId ? adjacency?.nodesById.get(nodeId) ?? null : null;
  const impactAllowed = user?.role === "owner" || user?.role === "auditor";
  const impactQuery = useQuery({
    queryKey: ["dataset-impact", nodeId],
    queryFn: () => apiRequest<ImpactResult>(`/api/datasets/${encodeURIComponent(nodeId!)}/impact`),
    enabled: Boolean(nodeId && selectedNode && impactAllowed),
    retry: false,
  });

  function setSelectedNodeUrl(id: string | null, replace = true) {
    const next = new URLSearchParams(searchParamsRef.current);
    if (id) next.set("node", id);
    else next.delete("node");
    setSearchParamsRef.current(next, { replace });
  }

  useEffect(() => {
    const timeoutId = window.setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => window.clearTimeout(timeoutId);
  }, [search]);

  useEffect(() => {
    if (!graph || !positions || !graphElement.current) return;
    const startedAt = performance.now();
    const elements: ElementDefinition[] = [
      ...graph.nodes.map((node) => ({
        data: { id: node.id, name: node.name, layer: node.layer, sensitivity: node.sensitivity },
        position: positions.get(node.id),
        classes: `sensitivity-${node.sensitivity}`,
      })),
      ...graph.edges.map((edge, index) => ({
        data: { id: `edge-${index}`, source: edge.source, target: edge.target },
      })),
    ];
    const cy = cytoscape({
      container: graphElement.current,
      elements,
      layout: { name: "preset", fit: true, padding: 48 },
      minZoom: 0.08,
      maxZoom: 3,
      hideEdgesOnViewport: true,
      textureOnViewport: true,
      style: [
        {
          selector: "node",
          style: {
            label: "data(name)",
            width: 18,
            height: 18,
            "background-color": "#64816c",
            "border-width": 1,
            "border-color": "#ffffff",
            color: "#1c3025",
            "font-family": "DM Sans, sans-serif",
            "font-size": 10,
            "min-zoomed-font-size": 9,
            "text-wrap": "wrap",
            "text-max-width": "115px",
            "text-valign": "bottom",
            "text-margin-y": 5,
            "text-background-color": "#ffffff",
            "text-background-opacity": 0.82,
            "text-background-padding": "2px",
          },
        },
        { selector: "node.sensitivity-public", style: { "background-color": "#32865c" } },
        { selector: "node.sensitivity-internal", style: { "background-color": "#50789c" } },
        { selector: "node.sensitivity-personal", style: { "background-color": "#a67820" } },
        { selector: "node.sensitivity-restricted", style: { "background-color": "#a54b40" } },
        {
          selector: "edge",
          style: {
            width: 1,
            opacity: 0.38,
            "line-color": "#84978a",
            "target-arrow-color": "#84978a",
            "target-arrow-shape": "triangle",
            "curve-style": "haystack",
            "haystack-radius": 0.45,
          },
        },
        { selector: ".lineage-dimmed", style: { opacity: 0.1, "text-opacity": 0.12 } },
        { selector: "edge.lineage-dimmed", style: { opacity: 0.035 } },
        { selector: ".lineage-related", style: { opacity: 1 } },
        { selector: "edge.lineage-related", style: { width: 2, opacity: 0.85, "line-color": "#427a53", "target-arrow-color": "#427a53" } },
        { selector: "node.lineage-focus", style: { width: 27, height: 27, "border-width": 4, "border-color": "#163e28", "z-index": 10 } },
      ],
    });
    cyRef.current = cy;

    const handleNodeTap = (event: cytoscape.EventObject) => {
      setSelectedNodeUrl(event.target.id());
    };
    const handleBackgroundTap = (event: cytoscape.EventObject) => {
      if (event.target !== cy) return;
      setSelectedNodeUrl(null);
    };
    cy.on("tap", "node", handleNodeTap);
    cy.on("tap", handleBackgroundTap);

    const logPrefix = stressMode ? "[lineage stress]" : "[lineage]";
    let lastPanAt = 0;
    let frameStartedAt = 0;
    let frameCount = 0;
    let frameId = 0;
    const sampleFrames = (timestamp: number) => {
      frameCount += 1;
      if (timestamp - frameStartedAt >= 1000) {
        console.info(`${logPrefix} pan FPS: ${frameCount}`);
        frameCount = 0;
        frameStartedAt = timestamp;
      }
      if (timestamp - lastPanAt > 250) {
        frameId = 0;
        return;
      }
      frameId = requestAnimationFrame(sampleFrames);
    };
    const handlePan = () => {
      lastPanAt = performance.now();
      if (!frameId) {
        frameStartedAt = lastPanAt;
        frameCount = 0;
        frameId = requestAnimationFrame(sampleFrames);
      }
    };
    cy.on("pan", handlePan);
    cy.ready(() => {
      setRendered(true);
      console.info(
        `${logPrefix} initial render (${graph.nodes.length} nodes, ${graph.edges.length} edges): ${(performance.now() - startedAt).toFixed(1)} ms`,
      );
    });

    return () => {
      if (frameId) cancelAnimationFrame(frameId);
      cy.destroy();
      cyRef.current = null;
      setRendered(false);
    };
  }, [adjacency, graph, positions, stressMode]);

  useEffect(() => {
    const cy = cyRef.current;
    if (!cy) return;
    if (!nodeId || !adjacency?.nodesById.has(nodeId)) {
      cy.batch(() => cy.elements().removeClass("lineage-dimmed lineage-related lineage-focus"));
      return;
    }

    const related = new Set([
      nodeId,
      ...traverse(nodeId, adjacency.upstream),
      ...traverse(nodeId, adjacency.downstream),
    ]);
    const startedAt = performance.now();
    cy.batch(() => {
      cy.elements().removeClass("lineage-dimmed lineage-related lineage-focus");
      cy.nodes().forEach((node) => {
        if (related.has(node.id())) node.addClass("lineage-related");
        else node.addClass("lineage-dimmed");
      });
      cy.edges().forEach((edge) => {
        if (related.has(edge.source().id()) && related.has(edge.target().id())) edge.addClass("lineage-related");
        else edge.addClass("lineage-dimmed");
      });
      cy.getElementById(nodeId).addClass("lineage-focus");
    });
    const logPrefix = stressMode ? "[lineage stress]" : "[lineage]";
    console.info(
      `${logPrefix} selection highlight (${graph?.nodes.length ?? 0} nodes): ${(performance.now() - startedAt).toFixed(1)} ms`,
    );
  }, [adjacency, graph, nodeId, rendered, stressMode]);

  useEffect(() => {
    if (!debouncedSearch || !adjacency || !rendered) return;
    const term = debouncedSearch.toLowerCase();
    const match = graph?.nodes.find((node) => node.id.toLowerCase() === term)
      ?? graph?.nodes.find((node) => node.name.toLowerCase().includes(term) || node.id.toLowerCase().includes(term));
    if (!match) {
      setSearchMessage("No matching dataset.");
      return;
    }
    setSearchMessage("");
    const cy = cyRef.current;
    if (!cy) return;
    const startedAt = performance.now();
    setSelectedNodeUrl(match.id);
    const logPrefix = stressMode ? "[lineage stress]" : "[lineage]";
    cy.animate({ center: { eles: cy.getElementById(match.id) }, zoom: Math.max(cy.zoom(), 1.05) }, {
      duration: 380,
      complete: () => {
        console.info(
          `${logPrefix} search focus (${graph?.nodes.length ?? 0} nodes): ${(performance.now() - startedAt).toFixed(1)} ms`,
        );
      },
    });
  }, [adjacency, debouncedSearch, graph, rendered, stressMode]);

  useEffect(() => {
    function clearSelection(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      setSearch("");
      setDebouncedSearch("");
      setSearchMessage("");
      setSelectedNodeUrl(null);
    }
    window.addEventListener("keydown", clearSelection);
    return () => window.removeEventListener("keydown", clearSelection);
  }, []);

  const upstream = selectedNode && adjacency ? [...traverse(selectedNode.id, adjacency.upstream)] : [];
  const downstream = selectedNode && adjacency ? [...traverse(selectedNode.id, adjacency.downstream)] : [];
  const activeRequests = impactQuery.data?.affected_requests ?? [];

  function chooseNode(id: string) {
    setSelectedNodeUrl(id);
  }

  function renderRelationshipList(title: string, ids: string[], icon: "up" | "down") {
    const Icon = icon === "up" ? ArrowUp : ArrowDown;
    return <section className="lineage-relations" aria-label={`${title} datasets`}>
      <h3><span><Icon size={15} aria-hidden="true" />{title}</span><small>{ids.length}</small></h3>
      {ids.length ? <ul>{ids.map((id) => {
        const node = adjacency?.nodesById.get(id);
        if (!node) return null;
        return <li key={id}><button type="button" onClick={() => chooseNode(id)}><span><strong>{node.name}</strong><small>{node.id} / {node.layer}</small></span><ArrowRight size={14} aria-hidden="true" /></button></li>;
      })}</ul> : <p className="lineage-list-empty">No {title.toLowerCase()} datasets.</p>}
    </section>;
  }

  return (
    <div className="lineage-explorer">
      <header className="consumer-page-heading lineage-heading">
        <div><p className="eyebrow">DATA RELATIONSHIPS</p><h1>Lineage</h1><p>Trace datasets across processing layers.</p></div>
        <span className="lineage-total">{graph ? `${graph.nodes.length} nodes / ${graph.edges.length} edges` : "Graph"}</span>
      </header>
      <div className="lineage-toolbar">
        <label className="search-field"><Search size={17} aria-hidden="true" /><span className="sr-only">Search graph by name or ID</span><input value={search} onChange={(event) => setSearch(event.target.value)} onKeyDown={(event) => { if (event.key === "Escape") setSearch(""); }} placeholder="Search by dataset name or ID" /></label>
        {nodeId && <button className="button button-secondary lineage-clear" type="button" onClick={() => setSelectedNodeUrl(null)}><X size={15} aria-hidden="true" /> Clear selection</button>}
      </div>
      {searchMessage && <p className="lineage-search-message" role="status">{searchMessage}</p>}
      {query.isPending ? <LoadingSkeleton rows={5} /> : query.error ? <ErrorState error={query.error} onRetry={() => void query.refetch()} /> : graph && <div className="lineage-workspace">
        <section className="lineage-canvas-panel" aria-label="Dataset lineage canvas">
          <div className="layer-legend" aria-label="Sensitivity legend">
            <span>Layer order</span>
            {layers.map((layer) => <span className="layer-legend-item" key={layer}>{layer}</span>)}
            <span className="legend-spacer" />
            {["public", "internal", "personal", "restricted"].map((sensitivity) => <span className="sensitivity-legend-item" key={sensitivity}><i className={`sensitivity-dot sensitivity-${sensitivity}`} />{sensitivity}</span>)}
          </div>
          <div className="lineage-column-labels" aria-hidden="true">{layers.map((layer) => <span key={layer}>{layer}</span>)}</div>
          <div className="lineage-canvas" ref={graphElement} role="img" aria-label="Interactive dataset graph. Use the upstream and downstream lists for keyboard navigation." />
          {stressMode && <span className="sr-only">Lineage performance stress mode active for 1,000 nodes.</span>}
        </section>
        <aside className="lineage-side-panel" aria-label="Selected dataset details">
          {!nodeId && <EmptyState title="Select a dataset" detail="Choose a node or search by name or ID to inspect its lineage." />}
          {nodeId && !selectedNode && <EmptyState title="Dataset not found" detail={`No graph node matches ${nodeId}.`} />}
          {selectedNode && <>
            <div className="lineage-selected-heading"><p className="eyebrow">SELECTED DATASET</p><h2>{selectedNode.name}</h2><p>{selectedNode.id} / {selectedNode.layer}</p><span className={`sensitivity-badge sensitivity-${selectedNode.sensitivity}`}>{selectedNode.sensitivity}</span></div>
            <div className="lineage-owners"><h3>Owners</h3><div>{selectedNode.owners.map((owner) => <span className="owner-chip" key={owner}>{owner}</span>)}</div></div>
            {renderRelationshipList("Upstream", upstream, "up")}
            {renderRelationshipList("Downstream", downstream, "down")}
            <section className="lineage-impact" aria-label="Access impact">
              <h3>Active access impact</h3>
              {!impactAllowed ? <EmptyState title="Impact unavailable" detail="Impact details are available to dataset owners and auditors." />
                : impactQuery.isPending ? <LoadingSkeleton rows={2} />
                  : impactQuery.error ? <ErrorState error={impactQuery.error} onRetry={() => void impactQuery.refetch()} />
                    : impactQuery.data && <>
                      <p className="impact-counts">{impactQuery.data.counts.downstream} downstream / {impactQuery.data.counts.affected_requests} active requests</p>
                      {activeRequests.length ? <ul className="impact-request-list">{activeRequests.map((request) => <li key={request.id}><strong>{request.consumer}</strong><span>{adjacency?.nodesById.get(request.dataset_id)?.name ?? request.dataset_id}</span><small>{request.granted_days} days / expires {new Date(request.expires_at).toLocaleString()}</small></li>)}</ul> : <EmptyState title="No active access requests" detail="There are no approved, unexpired requests for this dataset or its downstream datasets." />}
                    </>}
            </section>
          </>}
        </aside>
      </div>}
    </div>
  );
}