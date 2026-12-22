export interface ApiErrorBody {
  code: string;
  message: string;
  details: unknown;
}

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;

  constructor(status: number, body: ApiErrorBody) {
    super(body.message);
    this.name = "ApiError";
    this.status = status;
    this.code = body.code;
    this.details = body.details;
  }
}

let serverClockOffsetMs = 0;

export function getServerTimeMs(): number {
  return Date.now() + serverClockOffsetMs;
}

export async function apiRequest<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  headers.set("Accept", "application/json");
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(path, {
    ...options,
    headers,
    credentials: "include",
  });
  const serverDate = response.headers.get("Date");
  if (serverDate) {
    const serverTime = Date.parse(serverDate);
    if (Number.isFinite(serverTime)) serverClockOffsetMs = serverTime - Date.now();
  }
  const contentType = response.headers.get("content-type") ?? "";
  const body: unknown = contentType.includes("application/json")
    ? await response.json()
    : await response.text();

  if (!response.ok) {
    const errorBody = body && typeof body === "object" ? body as Partial<ApiErrorBody> : {};
    const error = new ApiError(response.status, {
      code: errorBody.code ?? `HTTP_${response.status}`,
      message: errorBody.message ?? response.statusText ?? "Request failed",
      details: errorBody.details ?? null,
    });
    if (response.status === 401 && error.code === "SESSION_EXPIRED") {
      window.dispatchEvent(new CustomEvent("accessgate:session-expired", {
        detail: { returnTo: `${window.location.pathname}${window.location.search}${window.location.hash}` },
      }));
    }
    if (response.status === 403 && error.code === "FORBIDDEN") {
      // The shared auth cookie may have been replaced by a login in another tab.
      window.dispatchEvent(new CustomEvent("accessgate:forbidden"));
    }
    throw error;
  }

  return body as T;
}