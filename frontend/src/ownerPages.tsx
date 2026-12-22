import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, ChevronDown, ChevronUp, LoaderCircle } from "lucide-react";

import { useAuth } from "./auth/AuthProvider";
import { ConflictBanner, EmptyState, ErrorState, LoadingSkeleton, notifyToast } from "./components/feedback";
import { useDialogFocus } from "./hooks/useDialogFocus";
import { apiRequest, ApiError } from "./lib/api";

const MAX_SELECTED = 50;
const PAGE_SIZE = 50;
const requestStatuses = ["pending", "approved", "denied", "revoked", "expired"] as const;
type RequestStatus = typeof requestStatuses[number];
type DecisionAction = "approve" | "deny";

interface OwnerRequest {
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
  status: RequestStatus;
  decided_by: string | null;
  decided_by_name: string | null;
  decided_at: string | null;
  expires_at: string | null;
  created_at: string;
  version: number;
}

interface OwnerRequestDetail extends OwnerRequest {
  audit_log: Array<{
    id: number;
    actor_label: string;
    at: string;
    from_state: string | null;
    to_state: string;
    reason: string;
  }>;
}

interface RequestPage {
  items: OwnerRequest[];
  total: number;
  page: number;
  page_size: number;
}

interface FailedRequest {
  id: string;
  name: string;
  reason: string;
}

interface BulkSummary {
  succeeded: number;
  failed: FailedRequest[];
}

interface BulkDecisionResult {
  id: string;
  ok: boolean;
  status: RequestStatus | null;
  granted_days: number | null;
  error: {
    code: string;
    message: string;
    details: {
      status?: RequestStatus;
      decided_by_name?: string | null;
      decided_at?: string | null;
      granted_days?: number | null;
      reason?: string;
    } | null;
  } | null;
}

function StatusBadge({ status }: { status: RequestStatus }) {
  return <span className={`state-tag state-${status}`}>{status}</span>;
}

function RequestQueryFeedback({ query }: { query: { isPending: boolean; error: unknown; refetch: () => unknown } }) {
  if (query.isPending) return <LoadingSkeleton rows={5} />;
  if (query.error) {
    return <><ConflictBanner error={query.error} /><ErrorState error={query.error} onRetry={() => void query.refetch()} /></>;
  }
  return null;
}

function alreadyDecidedReason(result: BulkDecisionResult): string {
  const details = result.error?.details;
  if (result.error?.code !== "ALREADY_DECIDED" || !details?.status) {
    return result.error?.message ?? "This request could not be updated.";
  }
  const status = details.status[0].toUpperCase() + details.status.slice(1);
  const actor = details.decided_by_name?.toLowerCase() ?? "another owner";
  const decidedAt = details.decided_at ? Date.parse(details.decided_at) : NaN;
  const seconds = Number.isFinite(decidedAt) ? Math.max(0, Math.floor((Date.now() - decidedAt) / 1000)) : null;
  const ago = seconds === null ? "recently" : `${seconds} second${seconds === 1 ? "" : "s"} ago`;
  const grant = details.granted_days ? ` for ${details.granted_days} days` : "";
  return `${status} by ${actor} ${ago}${grant}`;
}

function decisionErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "ALREADY_DECIDED") {
      const details = (error.details ?? {}) as {
        status?: RequestStatus;
        decided_by_name?: string | null;
        decided_at?: string | null;
        granted_days?: number | null;
      };
      if (details.status) {
        const status = details.status[0].toUpperCase() + details.status.slice(1);
        const actor = details.decided_by_name?.toLowerCase() ?? "another owner";
        const decidedAt = details.decided_at ? Date.parse(details.decided_at) : NaN;
        const seconds = Number.isFinite(decidedAt) ? Math.max(0, Math.floor((Date.now() - decidedAt) / 1000)) : null;
        const ago = seconds === null ? "recently" : `${seconds} second${seconds === 1 ? "" : "s"} ago`;
        const grant = details.granted_days ? ` for ${details.granted_days} days` : "";
        return `Already ${status.toLowerCase()} by ${actor} ${ago}${grant}. The page has been refreshed.`;
      }
    }
    return error.message;
  }
  return error instanceof Error ? error.message : "Could not update this request.";
}

function BulkDecisionDialog({
  action,
  count,
  sending,
  onCancel,
  onConfirm,
}: {
  action: DecisionAction;
  count: number;
  sending: boolean;
  onCancel: () => void;
  onConfirm: (reason: string, grantedDays: number | null) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [grantedDays, setGrantedDays] = useState("");
  const [error, setError] = useState("");
  const dialogRef = useRef<HTMLElement>(null);
  const isApprove = action === "approve";
  useDialogFocus(dialogRef, { onClose: sending ? undefined : onCancel });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isApprove && !reason.trim()) {
      setError("A reason is required to deny requests.");
      return;
    }
    if (isApprove && grantedDays && (!Number.isInteger(Number(grantedDays)) || Number(grantedDays) < 1 || Number(grantedDays) > 90)) {
      setError("Granted days must be a whole number from 1 to 90.");
      return;
    }
    await onConfirm(reason.trim(), grantedDays ? Number(grantedDays) : null);
  }

  return (
    <div className="dialog-backdrop">
      <section className="dialog owner-action-dialog" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="bulk-action-title">
        <p className="eyebrow">BULK DECISION</p>
        <h2 id="bulk-action-title">{isApprove ? "Approve" : "Deny"} {count} requests</h2>
        {isApprove && <p className="bulk-hint">Each request receives min(granted days, that request's requested days). Leave blank to use each request's requested duration.</p>}
        <form className="form-stack" onSubmit={submit} noValidate>
          <label htmlFor="bulk-reason">Reason {isApprove ? "(optional)" : "(required)"}</label>
          <textarea
            id="bulk-reason"
            rows={3}
            data-autofocus
            value={reason}
            aria-invalid={Boolean(error)}
            aria-describedby={error ? "bulk-decision-error" : undefined}
            onChange={(event) => setReason(event.target.value)}
          />
          {isApprove && <>
            <label htmlFor="bulk-granted-days">Granted days (optional)</label>
            <div className="day-stepper">
              <button type="button" aria-label="Decrease granted days" disabled={!grantedDays || Number(grantedDays) <= 1} onClick={() => setGrantedDays(String(Math.max(1, Number(grantedDays || 1) - 1)))}><ChevronDown size={18} /></button>
              <input id="bulk-granted-days" type="number" min={1} max={90} step={1} placeholder="Requested days" value={grantedDays} aria-invalid={Boolean(error)} aria-describedby={error ? "bulk-decision-error" : undefined} onChange={(event) => setGrantedDays(event.target.value)} />
              <button type="button" aria-label="Increase granted days" disabled={Number(grantedDays) >= 90} onClick={() => setGrantedDays(String(Math.min(90, Number(grantedDays || 0) + 1)))}><ChevronUp size={18} /></button>
              <span>days</span>
            </div>
          </>}
          {error && <p className="form-error" id="bulk-decision-error" role="alert">{error}</p>}
          <div className="dialog-actions">
            <button className="button button-secondary" type="button" onClick={onCancel} disabled={sending}>Cancel</button>
            <button className="button button-primary" type="submit" disabled={sending || (!isApprove && !reason.trim())}>
              {sending ? <LoaderCircle className="spin" size={17} /> : null}
              {isApprove ? "Approve selected" : "Deny selected"}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}

function BulkResultDialog({ summary, onClose }: { summary: BulkSummary; onClose: () => void }) {
  const dialogRef = useRef<HTMLElement>(null);
  useDialogFocus(dialogRef, { onClose });

  return (
    <div className="dialog-backdrop">
      <section className="dialog bulk-result-dialog" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="bulk-result-title">
        <p className="eyebrow">BULK DECISION COMPLETE</p>
        <h2 id="bulk-result-title" data-autofocus tabIndex={-1}>Results</h2>
        <p className="bulk-result-counts"><strong>{summary.succeeded} succeeded</strong><span>{summary.failed.length} failed</span></p>
        {summary.failed.length > 0 && <div className="bulk-failures">
          <h3>Requests to review</h3>
          <ul>{summary.failed.map((item) => <li key={item.id}><strong>{item.name}</strong><span>{item.reason}</span></li>)}</ul>
        </div>}
        <div className="dialog-actions">
          <button className="button button-primary" type="button" onClick={onClose}>Return to inbox</button>
        </div>
      </section>
    </div>
  );
}

export function OwnerInboxPage() {
  const queryClient = useQueryClient();
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const status = searchParams.get("status") ?? "pending";
  const page = Math.max(1, Number(searchParams.get("page") ?? 1));
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [limitMessage, setLimitMessage] = useState("");
  const [dialogAction, setDialogAction] = useState<DecisionAction | null>(null);
  const [sending, setSending] = useState(false);
  const [summary, setSummary] = useState<BulkSummary | null>(null);
  const query = useQuery({
    queryKey: ["inbox", status, page],
    queryFn: () => apiRequest<RequestPage>(`/api/requests?${new URLSearchParams({ status, page: String(page), page_size: String(PAGE_SIZE) })}`),
  });
  const pageIds = query.data?.items.filter((request) => request.status === "pending").map((request) => request.id) ?? [];
  const allPageSelected = pageIds.length > 0 && pageIds.every((id) => selectedIds.has(id));
  const pageCount = Math.max(1, Math.ceil((query.data?.total ?? 0) / PAGE_SIZE));

  useEffect(() => {
    const handleRequestEvent = (event: Event) => {
      const detail = (event as CustomEvent<{
        request_id: string;
        dataset_id: string;
        status: RequestStatus;
        actor_id?: string | null;
        actor_label?: string;
      }>).detail;
      if (!detail.actor_id || detail.actor_id === user?.id || !["approved", "denied", "revoked"].includes(detail.status)) return;
      const row = query.data?.items.find((request) => request.id === detail.request_id);
      if (!row) return;
      const actor = detail.actor_id.toLowerCase();
      notifyToast(`${actor} ${detail.status} this while you were looking.`);
    };
    window.addEventListener("accessgate:request-event", handleRequestEvent);
    return () => window.removeEventListener("accessgate:request-event", handleRequestEvent);
  }, [query.data, user?.id]);

  useEffect(() => {
    setSelectedIds(new Set());
  }, [status]);

  function updateInboxFilter(nextStatus: string, nextPage = 1) {
    setSearchParams({ status: nextStatus, page: String(nextPage) });
  }

  function toggleOne(id: string) {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (next.has(id)) {
        next.delete(id);
        setLimitMessage("");
      } else if (next.size < MAX_SELECTED) {
        next.add(id);
        setLimitMessage(next.size === MAX_SELECTED ? "Max 50 requests can be selected." : "");
      } else {
        setLimitMessage("Max 50 requests can be selected.");
      }
      return next;
    });
  }

  function togglePage() {
    if (allPageSelected) {
      setSelectedIds((current) => {
        const next = new Set(current);
        pageIds.forEach((id) => next.delete(id));
        setLimitMessage("");
        return next;
      });
      return;
    }

    setSelectedIds((current) => {
      const next = new Set(current);
      let hitLimit = false;
      for (const id of pageIds) {
        if (next.has(id)) continue;
        if (next.size >= MAX_SELECTED) {
          hitLimit = true;
          break;
        }
        next.add(id);
      }
      setLimitMessage(hitLimit ? "Max 50 requests can be selected." : next.size === MAX_SELECTED ? "Max 50 requests can be selected." : "");
      return next;
    });
  }

  async function submitBulkDecision(reason: string, grantedDays: number | null) {
    const ids = [...selectedIds];
    const targetStatus: RequestStatus = dialogAction === "approve" ? "approved" : "denied";
    const snapshots = queryClient.getQueriesData<RequestPage>({ queryKey: ["inbox"] });
    setSending(true);
    setDialogAction(null);

    for (const [queryKey, data] of snapshots) {
      if (!data) continue;
      queryClient.setQueryData<RequestPage>(queryKey, {
        ...data,
        items: data.items.map((item) => ids.includes(item.id) && item.status === "pending"
          ? {
              ...item,
              status: targetStatus,
              granted_days: dialogAction === "approve"
                ? Math.min(grantedDays ?? item.requested_days, item.requested_days)
                : null,
            }
          : item),
      });
    }

    try {
      const results = await apiRequest<BulkDecisionResult[]>("/api/requests/bulk-decision", {
        method: "POST",
        body: JSON.stringify({ ids, action: dialogAction, reason, granted_days: grantedDays }),
      });
      const byId = new Map(results.map((result) => [result.id, result]));
      const failures = results.filter((result) => !result.ok).map((result) => {
        const request = snapshots.flatMap(([, data]) => data?.items ?? []).find((item) => item.id === result.id);
        return { id: result.id, name: request?.dataset_name ?? request?.dataset_id ?? result.id, reason: alreadyDecidedReason(result) };
      });
      const failedIds = new Set(failures.map((item) => item.id));

      for (const [queryKey, data] of snapshots) {
        if (!data) continue;
        const cacheStatus = String(queryKey[1] ?? "pending");
        const updatedItems = data.items.map((item) => {
          const result = byId.get(item.id);
          if (!result) return item;
          if (result.ok) {
            return { ...item, status: result.status ?? targetStatus, granted_days: result.granted_days };
          }
          const details = result.error?.details;
          if (result.error?.code === "ALREADY_DECIDED" && details?.status) {
            return {
              ...item,
              status: details.status,
              decided_by_name: details.decided_by_name ?? null,
              decided_at: details.decided_at ?? null,
              granted_days: details.granted_days ?? null,
            };
          }
          return {
            ...item,
            status: "pending" as const,
            granted_days: null,
            decided_by: null,
            decided_by_name: null,
            decided_at: null,
            expires_at: null,
          };
        });
        const visibleItems = updatedItems.filter((item) => cacheStatus === "all" || item.status === cacheStatus);
        const removed = data.items.length - visibleItems.length;
        queryClient.setQueryData<RequestPage>(queryKey, {
          ...data,
          items: visibleItems,
          total: Math.max(0, data.total - removed),
        });
      }

      setSelectedIds(failedIds);
      setSummary({ succeeded: results.filter((result) => result.ok).length, failed: failures });
    } catch (error) {
      for (const [queryKey, data] of snapshots) {
        if (data) queryClient.setQueryData(queryKey, data);
      }
      setSelectedIds(new Set(ids));
      setSummary({
        succeeded: 0,
        failed: ids.map((id) => {
          const request = snapshots.flatMap(([, data]) => data?.items ?? []).find((item) => item.id === id);
          return { id, name: request?.dataset_name ?? id, reason: error instanceof Error ? error.message : "Request failed." };
        }),
      });
    } finally {
      setSending(false);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["inbox"] }),
        queryClient.invalidateQueries({ queryKey: ["request"] }),
      ]);
    }
  }

  return (
    <div className="owner-inbox-page">
      <header className="consumer-page-heading"><div><p className="eyebrow">OWNER WORKSPACE</p><h1>Request inbox</h1><p>Review and decide requests for datasets you own.</p></div></header>
      <div className="filter-bar" aria-label="Request status filter">
        {requestStatuses.map((value) => <button key={value} className={`filter-button ${status === value ? "selected" : ""}`} type="button" onClick={() => updateInboxFilter(value)}>{value}</button>)}
      </div>
      {status === "pending" && query.data?.items.length ? <div className="inbox-select-all">
        <label className="bulk-checkbox-label"><input type="checkbox" checked={allPageSelected} onChange={togglePage} aria-label="Select all pending requests on this page" /><span>Select all on this page</span></label>
        <span>{selectedIds.size} selected / max 50</span>
      </div> : null}
      {limitMessage && <p className="selection-limit-message" role="status">{limitMessage}</p>}
      <RequestQueryFeedback query={query} />
      {query.data && (query.data.items.length ? <div className="owner-request-list" aria-busy={query.isFetching}>
        {query.data.items.map((request) => {
          const selectable = request.status === "pending";
          const isSelected = selectedIds.has(request.id);
          return <article className={`owner-request-card ${isSelected ? "selected" : ""}`} key={request.id}>
            {selectable && <label className="request-select"><input type="checkbox" checked={isSelected} disabled={!isSelected && selectedIds.size >= MAX_SELECTED} onChange={() => toggleOne(request.id)} aria-label={`Select request for ${request.dataset_name}`} /></label>}
            {!selectable && <span className="request-select-placeholder" />}
            <Link className="owner-request-main" to={`/inbox/${request.id}`}>
              <span className="owner-request-topline"><strong>{request.dataset_name}</strong><StatusBadge status={request.status} /></span>
              <span className="owner-request-meta">{request.consumer_name} · {request.dataset_id} · requested {request.requested_days} days</span>
              <span className="owner-request-purpose">{request.purpose}</span>
            </Link>
            <Link className="owner-request-open" to={`/inbox/${request.id}`} aria-label={`Open request for ${request.dataset_name}`}><ArrowRight size={17} /></Link>
          </article>;
        })}
      </div> : query.data && <EmptyState title={status === "pending" ? "Inbox is clear" : `No ${status} requests`} detail="Requests for datasets you own will appear here." />)}
      {query.data && query.data.total > PAGE_SIZE && <nav className="pagination" aria-label="Inbox pages">
        <button className="button button-secondary" type="button" disabled={page <= 1} onClick={() => updateInboxFilter(status, page - 1)}>Previous</button>
        <span>Page {page} of {pageCount}</span>
        <button className="button button-secondary" type="button" disabled={page >= pageCount} onClick={() => updateInboxFilter(status, page + 1)}>Next</button>
      </nav>}
      {selectedIds.size > 0 && <div className="bulk-action-bar" role="region" aria-label="Selected request actions">
        <span><strong>{selectedIds.size}</strong> selected{selectedIds.size >= MAX_SELECTED ? " · max 50" : ""}</span>
        <div><button className="button button-secondary" type="button" onClick={() => setDialogAction("deny")}>Deny</button><button className="button button-primary" type="button" onClick={() => setDialogAction("approve")}>Approve</button></div>
      </div>}
      {dialogAction && <BulkDecisionDialog action={dialogAction} count={selectedIds.size} sending={sending} onCancel={() => setDialogAction(null)} onConfirm={submitBulkDecision} />}
      {summary && <BulkResultDialog summary={summary} onClose={() => setSummary(null)} />}
    </div>
  );
}
function RequestDecisionDialog({
  request,
  action,
  sending,
  errorMessage,
  onCancel,
  onConfirm,
}: {
  request: OwnerRequest;
  action: "approve" | "deny" | "revoke";
  sending: boolean;
  errorMessage: string;
  onCancel: () => void;
  onConfirm: (reason: string, grantedDays: number | null) => Promise<void>;
}) {
  const [reason, setReason] = useState("");
  const [grantedDays, setGrantedDays] = useState("");
  const [error, setError] = useState("");
  const dialogRef = useRef<HTMLElement>(null);
  const shownError = error || errorMessage;
  const grantError = Boolean(grantedDays) && (!Number.isInteger(Number(grantedDays)) || Number(grantedDays) < 1 || Number(grantedDays) > request.requested_days);
  useDialogFocus(dialogRef, { onClose: sending ? undefined : onCancel });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (action !== "approve" && !reason.trim()) {
      setError("A reason is required for this decision.");
      return;
    }
    if (grantError) {
      setError(`Granted days must be between 1 and ${request.requested_days}.`);
      return;
    }
    setError("");
    await onConfirm(reason.trim(), grantedDays ? Number(grantedDays) : null);
  }

  const title = action === "approve" ? "Approve request" : action === "deny" ? "Deny request" : "Revoke access";
  return <div className="dialog-backdrop"><section className="dialog owner-action-dialog" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="single-decision-title">
    <p className="eyebrow">{request.dataset_name}</p><h2 id="single-decision-title">{title}</h2>
    <form className="form-stack" onSubmit={submit} noValidate>
      {action === "approve" && <>
        <p className="bulk-hint" id="single-decision-hint">Requested duration: {request.requested_days} days. Grant from 1 to {request.requested_days} days.</p>
        <label htmlFor="single-granted-days">Granted days (optional)</label>
        <input id="single-granted-days" type="number" min={1} max={request.requested_days} step={1} value={grantedDays} data-autofocus aria-invalid={Boolean(shownError)} aria-describedby={`single-decision-hint${shownError ? " single-decision-error" : ""}`} onChange={(event) => setGrantedDays(event.target.value)} placeholder={`${request.requested_days} days`} />
      </>}
      <label htmlFor="single-decision-reason">Reason {action === "approve" ? "(optional)" : "(required)"}</label>
      <textarea id="single-decision-reason" rows={3} value={reason} data-autofocus={action !== "approve" ? true : undefined} aria-invalid={Boolean(shownError)} aria-describedby={shownError ? "single-decision-error" : undefined} onChange={(event) => setReason(event.target.value)} />
      {shownError && <p className="form-error" id="single-decision-error" role="alert">{shownError}</p>}
      <div className="dialog-actions"><button className="button button-secondary" type="button" onClick={onCancel} disabled={sending}>Cancel</button><button className="button button-primary" type="submit" disabled={sending || (action !== "approve" && !reason.trim())}>{sending ? "Saving…" : title}</button></div>
    </form>
  </section></div>;
}

export function OwnerRequestDetailPage() {
  const { id = "" } = useParams();
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["request", id], queryFn: () => apiRequest<OwnerRequestDetail>(`/api/requests/${encodeURIComponent(id)}`) });
  const [action, setAction] = useState<"approve" | "deny" | "revoke" | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [submitError, setSubmitError] = useState("");
  const request = query.data;

  function openDecision(nextAction: "approve" | "deny" | "revoke") {
    setError(null);
    setSubmitError("");
    setAction(nextAction);
  }

  function closeDecision() {
    setAction(null);
    setSubmitError("");
  }

  async function submitDecision(reason: string, grantedDays: number | null) {
    if (!request || !action) return;
    setSending(true);
    setError(null);
    setSubmitError("");
    const path = `/api/requests/${encodeURIComponent(request.id)}/${action}`;
    const body = action === "approve" ? { reason, granted_days: grantedDays } : { reason };
    try {
      const updated = await apiRequest<OwnerRequest>(path, { method: "POST", body: JSON.stringify(body) });
      queryClient.setQueryData<OwnerRequestDetail>(["request", id], (current) => current ? { ...current, ...updated } : current);
      setAction(null);
      notifyToast(`${request.dataset_name} request ${updated.status}.`);
      void queryClient.invalidateQueries({ queryKey: ["request", id] });
      void queryClient.invalidateQueries({ queryKey: ["inbox"] });
      void queryClient.invalidateQueries({ queryKey: ["requests"] });
      void queryClient.invalidateQueries({ queryKey: ["audit"] });
    } catch (reasonError) {
      if (reasonError instanceof ApiError && reasonError.code === "ALREADY_DECIDED") {
        setError(reasonError);
        setAction(null);
        notifyToast(decisionErrorMessage(reasonError), "error");
        void queryClient.invalidateQueries({ queryKey: ["request", id] });
        void queryClient.invalidateQueries({ queryKey: ["inbox"] });
        void queryClient.invalidateQueries({ queryKey: ["requests"] });
      } else {
        setSubmitError(decisionErrorMessage(reasonError));
      }
    } finally {
      setSending(false);
    }
  }

  return <>
    <Link className="back-link" to="/inbox">← Request inbox</Link>
    <RequestQueryFeedback query={query} />
    <ConflictBanner error={error} />
    {request && <>
      <header className="consumer-page-heading"><div><p className="eyebrow">REQUEST / {request.id.slice(0, 8)}</p><h1>{request.dataset_name}</h1><p>{request.dataset_id} · {request.consumer_name}</p></div><StatusBadge status={request.status} /></header>
      <section className="detail-section owner-request-detail"><h2>Request details</h2><dl><div><dt>Purpose</dt><dd>{request.purpose}</dd></div><div><dt>Requested</dt><dd>{request.requested_days} days</dd></div>{request.granted_days !== null && <div><dt>Granted</dt><dd>{request.granted_days} days</dd></div>}</dl></section>
      {request.status === "pending" && <div className="single-decision-actions"><button className="button button-secondary" type="button" onClick={() => openDecision("deny")}>Deny</button><button className="button button-primary" type="button" onClick={() => openDecision("approve")}>Approve</button></div>}
      {request.status === "approved" && <div className="single-decision-actions"><button className="button button-secondary" type="button" onClick={() => openDecision("revoke")}>Revoke access</button></div>}
      <section className="detail-section"><h2>History</h2>{request.audit_log.length ? <ol className="timeline">{request.audit_log.map((entry) => <li key={entry.id}><span className="timeline-dot" /><strong>{entry.to_state}</strong><span>{entry.actor_label}</span><time>{new Date(entry.at).toLocaleString()}</time>{entry.reason && <p>{entry.reason}</p>}</li>)}</ol> : <EmptyState title="No history available" detail="Request events will appear here." />}</section>
    </>}
    {request && action && <RequestDecisionDialog request={request} action={action} sending={sending} errorMessage={submitError} onCancel={closeDecision} onConfirm={submitDecision} />}
  </>;
}
