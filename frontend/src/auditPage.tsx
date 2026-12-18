import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";

import { EmptyState, ErrorState, LoadingSkeleton } from "./components/feedback";
import { apiRequest } from "./lib/api";

interface AuditItem {
  id: number;
  at: string;
  request_id: string;
  dataset_id: string;
  dataset_name: string;
  consumer_id: string;
  actor_label: string;
  from_state: string | null;
  to_state: string;
  reason: string;
  requested_days: number;
  granted_days: number | null;
}

interface AuditList {
  items: AuditItem[];
  total: number;
  page: number;
  page_size: number;
}

const STATES = ["pending", "approved", "denied", "revoked", "expired"];
const FROM_STATES = ["created", ...STATES];
const PAGE_SIZE = 25;

function isoToLocalInput(value: string): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function localInputToIso(value: string): string {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toISOString();
}

export function AuditPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [announcement, setAnnouncement] = useState("");

  const actor = searchParams.get("actor") ?? "";
  const fromState = searchParams.get("from_state") ?? "";
  const toState = searchParams.get("to_state") ?? searchParams.get("state") ?? "";
  const from = searchParams.get("from") ?? "";
  const to = searchParams.get("to") ?? "";
  const dataset = searchParams.get("dataset") ?? "";
  const requestId = searchParams.get("request_id") ?? "";
  const page = Math.max(1, Number(searchParams.get("page") ?? "1") || 1);

  const filterParams = new URLSearchParams();
  if (actor) filterParams.set("actor", actor);
  if (fromState) filterParams.set("from_state", fromState);
  if (toState) filterParams.set("to_state", toState);
  if (from) filterParams.set("from", from);
  if (to) filterParams.set("to", to);
  if (dataset) filterParams.set("dataset", dataset);
  if (requestId) filterParams.set("request_id", requestId);

  const queryParams = new URLSearchParams(filterParams);
  queryParams.set("page", String(page));
  queryParams.set("page_size", String(PAGE_SIZE));

  const query = useQuery({
    queryKey: ["audit", queryParams.toString()],
    queryFn: () => apiRequest<AuditList>(`/api/audit?${queryParams.toString()}`),
  });

  useEffect(() => {
    const onLiveEvent = (event: Event) => {
      const detail = (event as CustomEvent<{ dataset_id?: string; status?: string }>).detail;
      setAnnouncement(
        `New audit event: ${detail?.dataset_id ?? "request"} moved to ${detail?.status ?? "updated"}.`,
      );
    };
    window.addEventListener("accessgate:request-event", onLiveEvent);
    return () => window.removeEventListener("accessgate:request-event", onLiveEvent);
  }, []);

  function updateFilter(key: string, value: string) {
    setSearchParams(
      (current) => {
        const next = new URLSearchParams(current);
        if (value) next.set(key, value);
        else next.delete(key);
        if (key === "to_state") next.delete("state");
        next.set("page", "1");
        return next;
      },
      { replace: true },
    );
  }

  function changePage(nextPage: number) {
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      next.set("page", String(nextPage));
      return next;
    });
  }

  const totalPages = Math.max(1, Math.ceil((query.data?.total ?? 0) / PAGE_SIZE));
  const csvUrl = `/api/audit.csv${filterParams.toString() ? `?${filterParams.toString()}` : ""}`;

  function downloadCsv() {
    const anchor = document.createElement("a");
    anchor.href = csvUrl;
    anchor.download = "audit.csv";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
  }

  return (
    <>
      <div className="page-heading">
        <p className="eyebrow">OVERSIGHT</p>
        <h1>Audit log</h1>
        <p>Review request decisions and access changes.</p>
      </div>

      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {announcement}
      </div>

      <form className="audit-filters" onSubmit={(event) => event.preventDefault()}>
        <label>
          Actor
          <input
            value={actor}
            onChange={(e) => updateFilter("actor", e.target.value)}
            placeholder="Username or label"
          />
        </label>
        <label>
          From state
          <select value={fromState} onChange={(e) => updateFilter("from_state", e.target.value)}>
            <option value="">Any</option>
            {FROM_STATES.map((state) => (
              <option key={state} value={state}>{state}</option>
            ))}
          </select>
        </label>
        <label>
          To state
          <select value={toState} onChange={(e) => updateFilter("to_state", e.target.value)}>
            <option value="">Any</option>
            {STATES.map((state) => (
              <option key={state} value={state}>{state}</option>
            ))}
          </select>
        </label>
        <label>
          From
          <input
            type="datetime-local"
            value={isoToLocalInput(from)}
            onChange={(e) => updateFilter("from", localInputToIso(e.target.value))}
          />
        </label>
        <label>
          To
          <input
            type="datetime-local"
            value={isoToLocalInput(to)}
            onChange={(e) => updateFilter("to", localInputToIso(e.target.value))}
          />
        </label>
        <label>
          Dataset
          <input
            value={dataset}
            onChange={(e) => updateFilter("dataset", e.target.value)}
            placeholder="ID or name"
          />
        </label>
        <label>
          Request ID
          <input
            value={requestId}
            onChange={(e) => updateFilter("request_id", e.target.value)}
            placeholder="Full UUID"
          />
        </label>
        <button className="button button-secondary" type="button" onClick={downloadCsv}>
          Export CSV
        </button>
      </form>

      {query.isPending && <LoadingSkeleton rows={5} />}
      {query.isError && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}

      {query.data &&
        (query.data.items.length ? (
          <>
            <div className="audit-list">
              {query.data.items.map((item) => (
                <article className="audit-row" key={item.id}>
                  <div className="audit-state">
                    <span className={`state-tag ${item.to_state}`}>{item.to_state}</span>
                    <time>{new Date(item.at).toLocaleString()}</time>
                  </div>
                  <div className="audit-title">
                    <strong>{item.dataset_name}</strong>
                    <span>
                      {item.from_state ?? "created"} → {item.to_state}
                    </span>
                  </div>
                  <p>
                    {item.actor_label}
                    {" · "}requested {item.requested_days}d
                    {item.granted_days !== null ? `, granted ${item.granted_days}d` : ""}
                    {item.reason ? ` · ${item.reason}` : ""}
                  </p>
                </article>
              ))}
            </div>

            {query.data.total > PAGE_SIZE && (
              <nav className="pagination" aria-label="Audit pages">
                <button
                  className="button button-secondary"
                  type="button"
                  disabled={page <= 1}
                  onClick={() => changePage(page - 1)}
                >
                  Previous
                </button>
                <span>
                  Page {page} of {totalPages} ({query.data.total} events)
                </span>
                <button
                  className="button button-secondary"
                  type="button"
                  disabled={page >= totalPages}
                  onClick={() => changePage(page + 1)}
                >
                  Next
                </button>
              </nav>
            )}
          </>
        ) : (
          <EmptyState title="No audit events" detail="Try widening the selected filters." />
        ))}
    </>
  );
}
