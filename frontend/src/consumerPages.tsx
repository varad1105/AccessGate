import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, ChevronDown, ChevronUp, Clock3, Database, Plus, Search, X } from "lucide-react";

import { useAuth } from "./auth/AuthProvider";
import { ConflictBanner, EmptyState, ErrorState, LoadingSkeleton, notifyToast } from "./components/feedback";
import { useDialogFocus } from "./hooks/useDialogFocus";
import { apiRequest, ApiError, getServerTimeMs } from "./lib/api";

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

interface DatasetList {
  items: Dataset[];
  total: number;
  page: number;
  page_size: number;
}

interface AccessRequest {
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
  status: "pending" | "approved" | "denied" | "revoked" | "expired";
  expires_at: string | null;
  created_at: string;
}

interface RequestList {
  items: AccessRequest[];
  total: number;
  page: number;
  page_size: number;
}

interface FieldErrors {
  purpose?: string;
  days?: string;
}

const sensitivities = ["public", "internal", "personal", "restricted"];
const pageSize = 12;

function StateBadge({ status }: { status: AccessRequest["status"] }) {
  return <span className={`state-tag state-${status}`}>{status}</span>;
}

function DatasetCard({
  dataset,
  activeRequest,
  canRequest,
  onRequest,
}: {
  dataset: Dataset;
  activeRequest?: AccessRequest;
  canRequest: boolean;
  onRequest: (dataset: Dataset) => void;
}) {
  return (
    <article className="dataset-card">
      <Link className="dataset-card-heading" to={`/datasets/${dataset.id}`}>
        <span className="dataset-card-icon"><Database size={18} aria-hidden="true" /></span>
        <span className="dataset-card-title"><strong>{dataset.name}</strong><small>{dataset.id} / {dataset.layer}</small></span>
        <span className={`sensitivity-badge sensitivity-${dataset.sensitivity}`}>{dataset.sensitivity}</span>
      </Link>
      <p className="dataset-card-description">{dataset.description}</p>
      <div className="dataset-card-owners">
        <span>Owners</span>
        {dataset.owners.map((owner) => <span className="owner-chip" key={owner}>{owner}</span>)}
      </div>
      <div className="dataset-card-footer">
        <span className="dataset-row-count">{dataset.row_count_approx.toLocaleString()} rows</span>
        {activeRequest ? (
          <Link className="button button-secondary request-existing" to={`/my-requests/${activeRequest.id}`}>
            <StateBadge status={activeRequest.status} />
            View request
          </Link>
        ) : canRequest ? (
          <button className="button button-primary" type="button" onClick={() => onRequest(dataset)}>
            <Plus size={16} aria-hidden="true" /> Request access
          </button>
        ) : <Link className="button button-secondary" to={`/datasets/${dataset.id}`}>View dataset <ArrowRight size={16} aria-hidden="true" /></Link>}
      </div>
    </article>
  );
}

function validatePurpose(value: string): string | undefined {
  const length = Array.from(value.trim()).length;
  if (length < 20) return "Enter at least 20 characters.";
  if (length > 2000) return "Purpose must be 2,000 characters or fewer.";
  return undefined;
}

function validateDays(value: string): string | undefined {
  const parsed = Number(value);
  if (!value || !Number.isInteger(parsed) || parsed < 1 || parsed > 90) {
    return "Choose a whole number from 1 to 90 days.";
  }
  return undefined;
}

function getServerFieldErrors(error: ApiError): FieldErrors {
  const details = error.details as { errors?: Array<{ loc?: unknown[]; msg?: string }> } | null;
  const mapped: FieldErrors = {};
  for (const item of details?.errors ?? []) {
    const field = item.loc?.at(-1);
    if ((field === "purpose" || field === "days") && !mapped[field]) mapped[field] = item.msg;
  }
  return mapped;
}

function RequestAccessDialog({
  dataset,
  onClose,
}: {
  dataset: Dataset;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const [purpose, setPurpose] = useState("");
  const [days, setDays] = useState("30");
  const [touched, setTouched] = useState<Record<string, boolean>>({});
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({});
  const [serverError, setServerError] = useState("");
  const [duplicate, setDuplicate] = useState(false);
  const [sending, setSending] = useState(false);
  const dialogRef = useRef<HTMLElement>(null);
  const purposeLength = Array.from(purpose).length;
  useDialogFocus(dialogRef, { onClose: sending ? undefined : onClose });

  function updatePurpose(value: string) {
    setPurpose(value);
    if (touched.purpose) setFieldErrors((current) => ({ ...current, purpose: validatePurpose(value) }));
  }

  function updateDays(value: string) {
    setDays(value);
    if (touched.days) setFieldErrors((current) => ({ ...current, days: validateDays(value) }));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const errors = { purpose: validatePurpose(purpose), days: validateDays(days) };
    setTouched({ purpose: true, days: true });
    setFieldErrors(errors);
    setServerError("");
    setDuplicate(false);
    if (errors.purpose || errors.days) return;

    setSending(true);
    try {
      await apiRequest<AccessRequest>("/api/requests", {
        method: "POST",
        body: JSON.stringify({ dataset_id: dataset.id, purpose: purpose.trim(), days: Number(days) }),
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["requests"] }),
        queryClient.invalidateQueries({ queryKey: ["datasets"] }),
      ]);
      notifyToast(`Request sent for ${dataset.name}.`);
      onClose();
    } catch (error) {
      if (error instanceof ApiError && error.code === "DUPLICATE") {
        setDuplicate(true);
      } else if (error instanceof ApiError && error.code === "FORBIDDEN") {
        setServerError("Your session changed in another tab. Sign in as a consumer to request access.");
      } else if (error instanceof ApiError && error.status === 422) {
        const mapped = getServerFieldErrors(error);
        setFieldErrors((current) => ({ ...current, ...mapped }));
        if (!mapped.purpose && !mapped.days) setServerError(error.message);
      } else {
        setServerError(error instanceof Error ? error.message : "Could not submit the request.");
      }
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="request-dialog-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget && !sending) onClose(); }}>
      <section className="request-dialog" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="request-dialog-title">
        <header className="request-dialog-header">
          <div><p className="eyebrow">NEW ACCESS REQUEST</p><h2 id="request-dialog-title">{dataset.name}</h2><p>{dataset.id} / {dataset.sensitivity}</p></div>
          <button className="icon-button" type="button" aria-label="Close request form" onClick={onClose} disabled={sending}><X size={19} aria-hidden="true" /></button>
        </header>
        {duplicate && <div className="duplicate-message" role="alert"><Check size={17} aria-hidden="true" /><span>You already have an active request for this dataset. Check <Link to="/my-requests" onClick={onClose}>My requests</Link>.</span></div>}
        {serverError && <p className="form-error" role="alert">{serverError}</p>}
        <form className="form-stack request-form" onSubmit={submit} noValidate>
          <label htmlFor="request-purpose">Purpose</label>
          <textarea
            id="request-purpose"
            rows={4}
            maxLength={2000}
            data-autofocus
            value={purpose}
            aria-invalid={Boolean(touched.purpose && fieldErrors.purpose)}
            aria-describedby="purpose-count purpose-error"
            onBlur={() => { setTouched((current) => ({ ...current, purpose: true })); setFieldErrors((current) => ({ ...current, purpose: validatePurpose(purpose) })); }}
            onChange={(event) => updatePurpose(event.target.value)}
            placeholder="Describe the intended use of this data"
          />
          <div className="field-meta"><span id="purpose-count">{purposeLength} / 2000 characters - 20 minimum</span><span id="purpose-error" className="field-error">{touched.purpose ? fieldErrors.purpose : ""}</span></div>

          <label htmlFor="request-days">Duration</label>
          <div className="day-stepper">
            <button type="button" aria-label="Decrease duration" disabled={Number(days) <= 1} onClick={() => updateDays(String(Math.max(1, (Number(days) || 1) - 1)))}><ChevronDown size={18} /></button>
            <input
              id="request-days"
              type="number"
              min={1}
              max={90}
              step={1}
              inputMode="numeric"
              value={days}
              aria-invalid={Boolean(touched.days && fieldErrors.days)}
              aria-describedby="days-error"
              onBlur={() => { setTouched((current) => ({ ...current, days: true })); setFieldErrors((current) => ({ ...current, days: validateDays(days) })); }}
              onChange={(event) => updateDays(event.target.value)}
            />
            <button type="button" aria-label="Increase duration" disabled={Number(days) >= 90} onClick={() => updateDays(String(Math.min(90, (Number(days) || 0) + 1)))}><ChevronUp size={18} /></button>
            <span>days</span>
          </div>
          <p id="days-error" className="field-error">{touched.days ? fieldErrors.days : "Choose 1 to 90 days."}</p>

          <button className="button button-primary request-submit" type="submit" disabled={sending}>
            {sending ? "Sendingâ€¦" : "Submit request"}
            {!sending && <ArrowRight size={17} aria-hidden="true" />}
          </button>
        </form>
      </section>
    </div>
  );
}

export function ConsumerDatasetsPage() {
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [selectedSensitivities, setSelectedSensitivities] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [selectedDataset, setSelectedDataset] = useState<Dataset | null>(null);
  const { user } = useAuth();

  useEffect(() => {
    if (user && user.role !== "consumer") setSelectedDataset(null);
  }, [user]);

  useEffect(() => {
    const timeoutId = window.setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => window.clearTimeout(timeoutId);
  }, [search]);

  const query = useQuery({
    queryKey: ["datasets", debouncedSearch, selectedSensitivities, page, pageSize],
    queryFn: () => {
      const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
      if (debouncedSearch) params.set("q", debouncedSearch);
      selectedSensitivities.forEach((sensitivity) => params.append("sensitivity", sensitivity));
      return apiRequest<DatasetList>(`/api/datasets?${params}`);
    },
    placeholderData: keepPreviousData,
  });
  const activeRequests = useQuery({
    queryKey: ["requests", "dataset-active"],
    queryFn: () => apiRequest<RequestList>("/api/requests?status=pending&status=approved&page_size=100"),
    enabled: user?.role === "consumer",
  });
  const activeByDataset = new Map((activeRequests.data?.items ?? []).map((request) => [request.dataset_id, request]));
  const pageCount = Math.max(1, Math.ceil((query.data?.total ?? 0) / pageSize));

  function toggleSensitivity(value: string) {
    setPage(1);
    setSelectedSensitivities((current) => current.includes(value)
      ? current.filter((item) => item !== value)
      : [...current, value]);
  }

  return (
    <>
      <header className="consumer-page-heading">
        <div><p className="eyebrow">DATA CATALOG</p><h1>Datasets</h1><p>Browse data assets and request access with a clear purpose.</p></div>
        <span className="catalog-total">{query.data ? `${query.data.total} datasets` : "Catalog"}</span>
      </header>
      <div className="consumer-toolbar">
        <label className="search-field"><Search size={17} aria-hidden="true" /><span className="sr-only">Search datasets</span><input value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} placeholder="Search names and descriptions" /></label>
        <div className="sensitivity-filters" aria-label="Filter by sensitivity">
          {sensitivities.map((sensitivity) => <button key={sensitivity} className={`sensitivity-filter ${selectedSensitivities.includes(sensitivity) ? "selected" : ""}`} type="button" aria-pressed={selectedSensitivities.includes(sensitivity)} onClick={() => toggleSensitivity(sensitivity)}><span className={`sensitivity-dot sensitivity-${sensitivity}`} />{sensitivity}</button>)}
        </div>
      </div>

      {query.isPending ? <LoadingSkeleton rows={5} /> : query.error ? <><ConflictBanner error={query.error} /><ErrorState error={query.error} onRetry={() => void query.refetch()} /></> : null}
      {query.data && (query.data.items.length ? <>
        <div className={`dataset-card-grid ${query.isFetching ? "is-refreshing" : ""}`} aria-busy={query.isFetching}>
          {query.data.items.map((dataset) => <DatasetCard key={dataset.id} dataset={dataset} activeRequest={activeByDataset.get(dataset.id)} canRequest={user?.role === "consumer"} onRequest={setSelectedDataset} />)}
        </div>
        <nav className="pagination" aria-label="Dataset pages">
          <button className="button button-secondary" type="button" disabled={page <= 1} onClick={() => setPage((current) => current - 1)}><ArrowLeft size={16} aria-hidden="true" /> Previous</button>
          <span>Page {page} of {pageCount}</span>
          <button className="button button-secondary" type="button" disabled={page >= pageCount} onClick={() => setPage((current) => current + 1)}>Next <ArrowRight size={16} aria-hidden="true" /></button>
        </nav>
      </> : <EmptyState title="No datasets found" detail="Try another search or clear a sensitivity filter." />)}

      {selectedDataset && <RequestAccessDialog dataset={selectedDataset} onClose={() => setSelectedDataset(null)} />}
    </>
  );
}

function useServerClock() {
  const [now, setNow] = useState(getServerTimeMs);
  useEffect(() => {
    const intervalId = window.setInterval(() => setNow(getServerTimeMs()), 1000);
    return () => window.clearInterval(intervalId);
  }, []);
  return now;
}

function formatCountdown(expiresAt: string | null, now: number): string | null {
  if (!expiresAt) return null;
  const remaining = Math.ceil((Date.parse(expiresAt) - now) / 1000);
  if (remaining <= 0) return "Expired";
  const hours = Math.floor(remaining / 3600);
  const minutes = Math.floor((remaining % 3600) / 60);
  const seconds = remaining % 60;
  return `${hours}h ${minutes}m ${seconds}s`;
}

function RequestCard({ request, now, highlighted }: { request: AccessRequest; now: number; highlighted: boolean }) {
  const countdown = request.status === "approved" ? formatCountdown(request.expires_at, now) : null;
  return (
    <article className={`consumer-request-card ${highlighted ? "request-highlight" : ""}`}>
      <div className="consumer-request-heading">
        <div><p className="eyebrow">{request.dataset_id}</p><h2>{request.dataset_name}</h2></div>
        <StateBadge status={request.status} />
      </div>
      <p className="consumer-request-purpose">{request.purpose}</p>
      <div className="request-card-meta">
        {request.granted_days !== null
          ? <span>Requested {request.requested_days} days, granted {request.granted_days} days</span>
          : <span>Requested {request.requested_days} days</span>}
        {countdown && <span className={`expiry-countdown ${countdown === "Expired" ? "is-expired" : ""}`}><Clock3 size={14} aria-hidden="true" />{countdown === "Expired" ? "Expired" : `Expires in ${countdown}`}</span>}
      </div>
      <Link className="request-card-link" to={`/my-requests/${request.id}`}>View request <ArrowRight size={15} aria-hidden="true" /></Link>
    </article>
  );
}

export function ConsumerRequestsPage() {
  const query = useQuery({
    queryKey: ["requests", ""],
    queryFn: () => apiRequest<RequestList>("/api/requests?page_size=100"),
  });
  const now = useServerClock();
  const [announcement, setAnnouncement] = useState("");
  const [highlightedId, setHighlightedId] = useState("");
  const seenExpired = useRef(new Set<string>());

  useEffect(() => {
    const handleRequestEvent = (event: Event) => {
      const detail = (event as CustomEvent<{
        request_id: string;
        dataset_id: string;
        status: string;
        granted_days: number | null;
      }>).detail;
      const request = query.data?.items.find((item) => item.id === detail.request_id);
      const datasetName = request?.dataset_name ?? detail.dataset_id;
      const duration = detail.granted_days ? ` for ${detail.granted_days} days` : "";
      setHighlightedId(detail.request_id);
      setAnnouncement(`Request for ${datasetName} was ${detail.status}${duration}`);
      window.setTimeout(() => setHighlightedId((current) => current === detail.request_id ? "" : current), 2600);
    };
    window.addEventListener("accessgate:request-event", handleRequestEvent);
    return () => window.removeEventListener("accessgate:request-event", handleRequestEvent);
  }, [query.data]);

  useEffect(() => {
    for (const request of query.data?.items ?? []) {
      if (request.status !== "approved" || !request.expires_at || seenExpired.current.has(request.id)) continue;
      if (Date.parse(request.expires_at) <= now) {
        seenExpired.current.add(request.id);
        void query.refetch();
      }
    }
  }, [now, query.data, query.refetch]);

  return (
    <>
      <header className="consumer-page-heading request-list-heading"><div><p className="eyebrow">CONSUMER WORKSPACE</p><h1>My requests</h1><p>Track request decisions and active access periods.</p></div></header>
      <div className="sr-only" aria-live="polite" aria-atomic="true">{announcement}</div>
      {query.isPending ? <LoadingSkeleton rows={4} /> : query.error ? <><ConflictBanner error={query.error} /><ErrorState error={query.error} onRetry={() => void query.refetch()} /></> : null}
      {query.data && (query.data.items.length ? <div className="consumer-request-list" aria-busy={query.isFetching}>
        {query.data.items.map((request) => <RequestCard key={request.id} request={request} now={now} highlighted={highlightedId === request.id} />)}
      </div> : <EmptyState title="No requests yet" detail="When you ask for access to a dataset, the request and its decision history will appear here." />)}
    </>
  );
}
