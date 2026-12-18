import { useEffect, useRef, useState, type FormEvent } from "react";
import { AlertTriangle, Check, LoaderCircle, RotateCw, X } from "lucide-react";

import { useDialogFocus } from "../hooks/useDialogFocus";
import { ApiError } from "../lib/api";

export function LoadingSkeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="loading-skeleton" aria-label="Loading" aria-busy="true">
      {Array.from({ length: rows }, (_, index) => <span key={index} />)}
    </div>
  );
}

export function EmptyState({ title, detail }: { title: string; detail: string }) {
  return (
    <section className="empty-state" aria-live="polite">
      <span className="empty-state-mark"><Check size={18} aria-hidden="true" /></span>
      <div><h2>{title}</h2><p>{detail}</p></div>
    </section>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const message = error instanceof Error ? error.message : "Something went wrong while loading this view.";
  return (
    <section className="error-state" role="alert">
      <AlertTriangle size={19} aria-hidden="true" />
      <div><h2>Could not load this view</h2><p>{message}</p></div>
      <button className="button button-secondary" type="button" onClick={onRetry}>
        <RotateCw size={16} aria-hidden="true" /> Retry
      </button>
    </section>
  );
}

export function ConflictBanner({ error }: { error: unknown }) {
  if (!(error instanceof ApiError) || error.status !== 409) return null;
  return (
    <div className="conflict-banner" role="alert">
      <AlertTriangle size={17} aria-hidden="true" />
      <span>{error.message}</span>
    </div>
  );
}

interface ToastItem {
  id: number;
  message: string;
  kind: "success" | "error";
}

let toastId = 0;

export function notifyToast(message: string, kind: ToastItem["kind"] = "success") {
  window.dispatchEvent(new CustomEvent("accessgate:toast", { detail: { message, kind } }));
}

export function ToastRegion() {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  useEffect(() => {
    const addToast = (event: Event) => {
      const detail = (event as CustomEvent<Omit<ToastItem, "id">>).detail;
      const id = ++toastId;
      setToasts((current) => [...current, { ...detail, id }]);
      window.setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), 4500);
    };
    window.addEventListener("accessgate:toast", addToast);
    return () => window.removeEventListener("accessgate:toast", addToast);
  }, []);

  const latestError = [...toasts].reverse().find((toast) => toast.kind === "error")?.message ?? "";
  return (
    <>
      <div className="sr-only" role="alert" aria-live="assertive" aria-atomic="true">{latestError}</div>
      <div className="toast-region" aria-live="polite" aria-label="Notifications">
        {toasts.map((toast) => (
          <div className={`toast ${toast.kind}`} key={toast.id}>
            {toast.kind === "success" ? <Check size={16} /> : <AlertTriangle size={16} />}
            <span>{toast.message}</span>
            <button className="toast-close" type="button" aria-label="Dismiss notification" onClick={() => setToasts((items) => items.filter((item) => item.id !== toast.id))}>
              <X size={15} />
            </button>
          </div>
        ))}
      </div>
    </>
  );
}

export function SessionExpiredDialog({
  open,
  onSubmit,
  onSignOut,
}: {
  open: boolean;
  onSubmit: (username: string, password: string) => Promise<void>;
  onSignOut: () => Promise<void>;
}) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const dialogRef = useRef<HTMLElement>(null);
  // Required modal: focus is trapped, but Escape cannot dismiss it before re-authentication.
  useDialogFocus(dialogRef, { active: open });

  if (!open) return null;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await onSubmit(username, password);
      setPassword("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Sign in failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dialog-backdrop">
      <section className="dialog" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="session-title">
        <p className="eyebrow">SESSION ENDED</p>
        <h2 id="session-title">Sign in to continue</h2>
        <p>Your current page will be restored after you sign in.</p>
        <form className="form-stack" onSubmit={submit}>
          <label>Username<input autoComplete="username" required data-autofocus aria-invalid={Boolean(error)} aria-describedby={error ? "session-error" : undefined} value={username} onChange={(event) => setUsername(event.target.value)} /></label>
          <label>Password<input autoComplete="current-password" type="password" required aria-invalid={Boolean(error)} aria-describedby={error ? "session-error" : undefined} value={password} onChange={(event) => setPassword(event.target.value)} /></label>
          {error && <p className="form-error" id="session-error" role="alert">{error}</p>}
          <button className="button button-primary" type="submit" disabled={busy}>
            {busy ? <LoaderCircle className="spin" size={17} /> : null}
            Sign in again
          </button>
          <button className="text-button" type="button" onClick={() => void onSignOut()}>Sign out instead</button>
        </form>
      </section>
    </div>
  );
}