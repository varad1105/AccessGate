import { useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowDownRight, ArrowRight, Database, LockKeyhole, Search } from "lucide-react";

import { useAuth, type Role } from "./auth/AuthProvider";
import { ConflictBanner, EmptyState, ErrorState, LoadingSkeleton, notifyToast } from "./components/feedback";
import { apiRequest } from "./lib/api";

interface Dataset {
  id: string;
  name: string;
  layer: string;
  sensitivity: string;
  description: string;
  row_count_approx: number;
  last_updated: string;
  owners: string[];
}

interface DatasetList { items: Dataset[]; total: number; page: number; page_size: number }
interface RequestItem {
  id: string;
  dataset_id: string;
  dataset_name: string;
  dataset_layer: string;
  dataset_sensitivity: string;
  consumer_id: string;
  consumer_name: string;
  purpose: string;
  requested_days: number;
  granted_days: number | null;
  status: string;
  decided_at: string | null;
  expires_at: string | null;
  created_at: string;
}
interface RequestList { items: RequestItem[]; total: number; page: number; page_size: number }
interface RequestDetail extends RequestItem { audit_log: Array<{ id: number; actor_label: string; at: string; from_state: string | null; to_state: string; reason: string }> }
interface Graph { nodes: Array<Pick<Dataset, "id" | "name" | "layer" | "sensitivity" | "owners">>; edges: Array<{ source: string; target: string }> }
interface AuditList { items: Array<{ id: number; at: string; request_id: string; dataset_id: string; dataset_name: string; consumer_id: string; actor_label: string; from_state: string | null; to_state: string; reason: string; requested_days: number; granted_days: number | null }>; total: number }

function PageHeading({ eyebrow, title, detail }: { eyebrow: string; title: string; detail: string }) {
  return <div className="page-heading"><p className="eyebrow">{eyebrow}</p><h1>{title}</h1><p>{detail}</p></div>;
}

function StateTag({ value }: { value: string }) {
  return <span className={`state-tag state-${value}`}>{value}</span>;
}

function QueryFeedback({ query }: { query: { isPending: boolean; error: unknown; refetch: () => unknown } }) {
  if (query.isPending) return <LoadingSkeleton />;
  if (query.error) {
    return <><ConflictBanner error={query.error} /><ErrorState error={query.error} onRetry={() => void query.refetch()} /></>;
  }
  return null;
}

export function LoginPage({ roleHome }: { roleHome: Record<Role, string> }) {
  const { login, user, loading } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  const stateReturn = (location.state as { returnTo?: string } | null)?.returnTo;
  const queryReturn = new URLSearchParams(location.search).get("next");
  const returnTo = stateReturn?.startsWith("/") && !stateReturn.startsWith("//")
    ? stateReturn
    : queryReturn?.startsWith("/") && !queryReturn.startsWith("//") ? queryReturn : null;
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  if (loading) return <main className="login-page"><LoadingSkeleton rows={3} /></main>;
  if (user) return <Navigate to={returnTo ?? roleHome[user.role]} replace />;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const authenticated = await login(username, password);
      notifyToast(`Signed in as ${authenticated.display_name}.`);
      navigate(returnTo ?? roleHome[authenticated.role], { replace: true });
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not sign in.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-page">
      <Link className="brand login-brand" to="/"><span className="brand-mark"><LockKeyhole size={19} /></span><span>AccessGate</span></Link>
      <section className="login-content">
        <p className="eyebrow">DATA SPACE / ACCESS CONTROL</p>
        <h1>Sign in to your workspace.</h1>
        <p className="login-intro">Review data access with the right context and clear ownership.</p>
        <form className="form-stack login-form" onSubmit={submit}>
          <label>Username<input autoComplete="username" required value={username} onChange={(event) => setUsername(event.target.value)} /></label>
          <label>Password<input autoComplete="current-password" type="password" required value={password} onChange={(event) => setPassword(event.target.value)} /></label>
          {error && <p className="form-error" role="alert">{error}</p>}
          <button className="button button-primary" type="submit" disabled={busy}>{busy ? "Signing in…" : "Sign in"}<ArrowRight size={17} /></button>
        </form>
      </section>
    </main>
  );
}

export function DatasetsPage() {
  const [search, setSearch] = useState("");
  const query = useQuery({
    queryKey: ["datasets", search],
    queryFn: () => apiRequest<DatasetList>(`/api/datasets?page_size=100${search ? `&q=${encodeURIComponent(search)}` : ""}`),
  });

  return (
    <>
      <PageHeading eyebrow="DATA CATALOG" title="Datasets" detail="Browse the data assets available in this space." />
      <div className="toolbar">
        <label className="search-field"><Search size={17} aria-hidden="true" /><span className="sr-only">Search datasets</span><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search datasets" /></label>
        <span className="result-count">{query.data ? `${query.data.total} datasets` : "Catalog"}</span>
      </div>
      <QueryFeedback query={query} />
      {query.data && (query.data.items.length ? (
        <div className="data-list" role="list">
          {query.data.items.map((dataset) => <Link className="data-row" role="listitem" to={`/datasets/${dataset.id}`} key={dataset.id}>
            <span className="row-icon"><Database size={18} aria-hidden="true" /></span>
            <span className="row-main"><strong>{dataset.name}</strong><small>{dataset.id} · {dataset.layer} · {dataset.sensitivity}</small></span>
            <span className="row-meta">{dataset.row_count_approx.toLocaleString()} rows</span>
            <ArrowRight className="row-arrow" size={17} aria-hidden="true" />
          </Link>)}
        </div>
      ) : <EmptyState title="No datasets found" detail="Try another name or description." />)}
    </>
  );
}

export function DatasetDetailPage() {
  const { id = "" } = useParams();
  const query = useQuery({ queryKey: ["dataset", id], queryFn: () => apiRequest<Dataset>(`/api/datasets/${encodeURIComponent(id)}`) });
  const dataset = query.data;

  return <>
    <Link className="back-link" to="/datasets">← All datasets</Link>
    <QueryFeedback query={query} />
    {dataset && <>
      <PageHeading eyebrow={`DATASET / ${dataset.id}`} title={dataset.name} detail={dataset.description} />
      <div className="detail-grid">
        <section className="detail-section"><h2>Classification</h2><dl><div><dt>Layer</dt><dd>{dataset.layer}</dd></div><div><dt>Sensitivity</dt><dd><StateTag value={dataset.sensitivity} /></dd></div><div><dt>Approximate rows</dt><dd>{dataset.row_count_approx.toLocaleString()}</dd></div><div><dt>Last updated</dt><dd>{dataset.last_updated}</dd></div></dl></section>
        <section className="detail-section"><h2>Dataset owners</h2><ul className="owner-list">{dataset.owners.map((owner) => <li key={owner}>{owner}</li>)}</ul></section>
      </div>
      <Link className="button button-secondary inline-button" to={`/lineage?node=${encodeURIComponent(dataset.id)}`}>View in lineage <ArrowDownRight size={16} /></Link>
    </>}
  </>;
}

export function RequestsPage({ mode }: { mode: "mine" | "inbox" }) {
  const [searchParams, setSearchParams] = useSearchParams();
  const status = mode === "inbox" ? searchParams.get("status") ?? "pending" : "";
  const params = new URLSearchParams({ page_size: "100" });
  if (status) params.set("status", status);
  const query = useQuery({
    queryKey: [mode === "inbox" ? "inbox" : "requests", status],
    queryFn: () => apiRequest<RequestList>(`/api/requests?${params.toString()}`),
  });
  const title = mode === "inbox" ? "Request inbox" : "My requests";

  return <>
    <PageHeading eyebrow={mode === "inbox" ? "OWNER WORKSPACE" : "CONSUMER WORKSPACE"} title={title} detail={mode === "inbox" ? "Review requests for datasets you own." : "Track decisions and access periods for your requests."} />
    {mode === "inbox" && <div className="filter-bar" aria-label="Request status filter">
      {["pending", "approved", "denied"].map((value) => <button key={value} className={`filter-button ${status === value ? "selected" : ""}`} type="button" onClick={() => setSearchParams({ status: value })}>{value}</button>)}
    </div>}
    <QueryFeedback query={query} />
    {query.data && (query.data.items.length ? <div className="data-list" role="list">
      {query.data.items.map((request) => {
        const row = <>
          <span className="row-main"><strong>{request.dataset_name}</strong><small>{mode === "inbox" ? request.consumer_name : request.purpose}</small></span>
          <span className="request-days">{request.granted_days ?? request.requested_days} days</span>
          <StateTag value={request.status} />
          {mode === "mine" && <ArrowRight className="row-arrow" size={17} aria-hidden="true" />}
        </>;
        return mode === "mine"
          ? <Link className="data-row request-row" role="listitem" to={`/my-requests/${request.id}`} key={request.id}>{row}</Link>
          : <div className="data-row request-row" role="listitem" key={request.id}>{row}</div>;
      })}
    </div> : <EmptyState title={mode === "inbox" ? "Inbox is clear" : "No requests yet"} detail={mode === "inbox" ? "There are no requests in this status." : "Requests you create will be listed here."} />)}
  </>;
}

export function RequestDetailPage() {
  const { id = "" } = useParams();
  const query = useQuery({ queryKey: ["request", id], queryFn: () => apiRequest<RequestDetail>(`/api/requests/${encodeURIComponent(id)}`) });
  const request = query.data;
  return <>
    <Link className="back-link" to="/my-requests">← My requests</Link>
    <QueryFeedback query={query} />
    {request && <>
      <PageHeading eyebrow={`REQUEST / ${request.id.slice(0, 8)}`} title={request.dataset_name} detail={request.purpose} />
      <section className="detail-section request-summary"><h2>Request status</h2><div className="summary-line"><StateTag value={request.status} /><span>{request.granted_days ?? request.requested_days} days requested</span>{request.expires_at && <span>Expires {new Date(request.expires_at).toLocaleString()}</span>}</div></section>
      <section className="detail-section"><h2>History</h2>{request.audit_log.length ? <ol className="timeline">{request.audit_log.map((entry) => <li key={entry.id}><span className="timeline-dot" /><strong>{entry.to_state}</strong><span>{entry.actor_label}</span><time>{new Date(entry.at).toLocaleString()}</time>{entry.reason && <p>{entry.reason}</p>}</li>)}</ol> : <EmptyState title="No history available" detail="Request events will appear here." />}</section>
    </>}
  </>;
}

export function LineagePage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const query = useQuery({ queryKey: ["graph"], queryFn: () => apiRequest<Graph>("/api/graph") });
  const selectedId = searchParams.get("node");
  const search = searchParams.get("q")?.toLowerCase() ?? "";
  const selected = query.data?.nodes.find((node) => node.id === selectedId) ?? null;
  const adjacent = query.data?.edges.filter((edge) => edge.source === selectedId || edge.target === selectedId) ?? [];

  return <>
    <PageHeading eyebrow="DATA RELATIONSHIPS" title="Lineage" detail="Explore upstream and downstream dataset connections." />
    <QueryFeedback query={query} />
    {query.data && <div className="lineage-layout">
      <section className="lineage-browser" aria-label="Dataset graph nodes">
        <label className="search-field"><Search size={17} aria-hidden="true" /><span className="sr-only">Filter graph nodes</span><input placeholder="Filter nodes" value={searchParams.get("q") ?? ""} onChange={(event) => setSearchParams((current) => { const next = new URLSearchParams(current); if (event.target.value) next.set("q", event.target.value); else next.delete("q"); return next; }, { replace: true })} /></label>
        <div className="node-list">{query.data.nodes.filter((node) => !search || node.name.toLowerCase().includes(search)).map((node) => <button className={`node-button ${selectedId === node.id ? "selected" : ""}`} key={node.id} type="button" onClick={() => setSearchParams((current) => { const next = new URLSearchParams(current); next.set("node", node.id); return next; })}><span className="node-id">{node.id}</span><span>{node.name}</span><small>{node.layer} · {node.sensitivity}</small></button>)}</div>
      </section>
      <section className="lineage-detail">
        {selected ? <>
          <p className="eyebrow">SELECTED DATASET</p><h2>{selected.name}</h2><p className="muted">{selected.id} · {selected.layer} · {selected.sensitivity}</p>
          <h3>Connected datasets <span className="result-count">{adjacent.length}</span></h3>
          {adjacent.length ? <ul className="connection-list">{adjacent.map((edge) => { const upstream = edge.target === selected.id; const nodeId = upstream ? edge.source : edge.target; const node = query.data.nodes.find((item) => item.id === nodeId); return <li key={`${edge.source}-${edge.target}`}><span className="connection-direction">{upstream ? "Upstream" : "Downstream"}</span><button type="button" onClick={() => setSearchParams((current) => { const next = new URLSearchParams(current); next.set("node", nodeId); return next; })}>{node?.name ?? nodeId}<ArrowRight size={15} /></button></li>; })}</ul> : <EmptyState title="No direct connections" detail="No edges connect directly to this dataset." />}
        </> : <EmptyState title="Select a dataset" detail="Choose a node to inspect its direct connections." />}
      </section>
    </div>}
  </>;
}

export function AuditPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const actor = searchParams.get("actor") ?? "";
  const state = searchParams.get("state") ?? "";
  const from = searchParams.get("from") ?? "";
  const to = searchParams.get("to") ?? "";
  const query = useQuery({
    queryKey: ["audit", actor, state, from, to],
    queryFn: () => {
      const params = new URLSearchParams({ page_size: "100" });
      if (actor) params.set("actor", actor);
      if (state) params.set("state", state);
      if (from) params.set("from", from);
      if (to) params.set("to", to);
      return apiRequest<AuditList>(`/api/audit?${params.toString()}`);
    },
  });

  function updateFilter(key: string, value: string) {
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      if (value) next.set(key, value);
      else next.delete(key);
      return next;
    }, { replace: true });
  }

  return <>
    <PageHeading eyebrow="OVERSIGHT" title="Audit log" detail="Review request decisions and access changes." />
    <form className="audit-filters" onSubmit={(event) => event.preventDefault()}>
      <label>Actor<input value={actor} onChange={(event) => updateFilter("actor", event.target.value)} placeholder="Username or label" /></label>
      <label>State<select value={state} onChange={(event) => updateFilter("state", event.target.value)}><option value="">All states</option>{["pending", "approved", "denied", "revoked", "expired"].map((item) => <option key={item}>{item}</option>)}</select></label>
      <label>From<input type="datetime-local" value={from.slice(0, 16)} onChange={(event) => updateFilter("from", event.target.value ? new Date(event.target.value).toISOString() : "")} /></label>
      <label>To<input type="datetime-local" value={to.slice(0, 16)} onChange={(event) => updateFilter("to", event.target.value ? new Date(event.target.value).toISOString() : "")} /></label>
    </form>
    <QueryFeedback query={query} />
    {query.data && (query.data.items.length ? <div className="audit-list">{query.data.items.map((item) => <article className="audit-row" key={item.id}><div className="audit-state"><StateTag value={item.to_state} /><time>{new Date(item.at).toLocaleString()}</time></div><div className="audit-title"><strong>{item.dataset_name}</strong><span>{item.from_state ?? "created"} → {item.to_state}</span></div><p>{item.actor_label}{item.reason ? ` · ${item.reason}` : ""}</p></article>)}</div> : <EmptyState title="No audit events" detail="Try widening the selected filters." />)}
  </>;
}

export function NotAllowedPage() {
  const { user } = useAuth();
  return <main className="notice-page"><span className="notice-mark"><LockKeyhole size={23} /></span><p className="eyebrow">ACCESS RESTRICTED</p><h1>Not allowed</h1><p>Your {user?.role ?? "account"} role cannot open this page.</p><Link className="button button-secondary" to={user ? "/datasets" : "/login"}>Return to an available page <ArrowRight size={16} /></Link></main>;
}

export function NotFoundPage() {
  return <main className="notice-page"><span className="notice-mark"><Database size={23} /></span><p className="eyebrow">404 / NOT FOUND</p><h1>This page is unavailable.</h1><p>The address may be outdated, or the page may have moved.</p><Link className="button button-secondary" to="/datasets">Browse datasets <ArrowRight size={16} /></Link></main>;
}