/**
 * Thin fetch wrapper for the AgentFi FastAPI backend.
 * - Adds the JWT Bearer header
 * - Unwraps the canonical error envelope { error: { code, message } }
 * - Never talks to Supabase directly (see docs/backend-supabase-notes.md)
 */

export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");
const TOKEN_KEY = "agentfi_token";

export class ApiError extends Error {
  status: number;
  code: string;
  headers: Headers | null;
  details: unknown;

  constructor(status: number, code: string, message: string, headers: Headers | null = null, details?: unknown) {
    super(message);
    this.status = status;
    this.code = code;
    this.headers = headers;
    this.details = details;
  }

  /** Seconds to wait from a Retry-After header (429s) */
  get retryAfter(): number | null {
    const v = this.headers?.get("Retry-After");
    return v ? Number(v) : null;
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string | null) {
  try {
    if (token) window.localStorage.setItem(TOKEN_KEY, token);
    else window.localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* storage unavailable — session-only auth */
  }
}

type Query = Record<string, string | number | boolean | null | undefined | (string | number)[]>;

export function buildQuery(q?: Query): string {
  if (!q) return "";
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(q)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) v.forEach((x) => p.append(k, String(x)));
    else p.append(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

export interface RequestOptions {
  method?: string;
  query?: Query;
  body?: unknown;
  form?: FormData;
  timeoutMs?: number;
  signal?: AbortSignal;
}

export interface ApiResult<T> {
  data: T;
  headers: Headers;
}

/** Fires when any request returns 401 so the auth provider can log out */
export const UNAUTHORIZED_EVENT = "agentfi:unauthorized";

export async function apiRaw<T>(path: string, opts: RequestOptions = {}): Promise<ApiResult<T>> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  let body: BodyInit | undefined;
  if (opts.form) body = opts.form;
  else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }

  const controller = new AbortController();
  const timer = opts.timeoutMs ? setTimeout(() => controller.abort("timeout"), opts.timeoutMs) : null;
  opts.signal?.addEventListener("abort", () => controller.abort());

  let res: Response;
  try {
    res = await fetch(`${API_URL}/api${path}${buildQuery(opts.query)}`, {
      method: opts.method || (body ? "POST" : "GET"),
      headers,
      body,
      signal: controller.signal,
    });
  } catch {
    if (controller.signal.aborted && controller.signal.reason === "timeout") {
      throw new ApiError(0, "CLIENT_TIMEOUT", "The request took too long. Please try again.");
    }
    throw new ApiError(0, "NETWORK_ERROR", `Cannot reach the AgentFi API at ${API_URL}. Is the backend running?`);
  } finally {
    if (timer) clearTimeout(timer);
  }

  if (res.status === 204) return { data: undefined as T, headers: res.headers };

  const isJson = (res.headers.get("content-type") || "").includes("application/json");
  const payload = isJson ? await res.json().catch(() => null) : await res.text();

  if (!res.ok) {
    const env = (payload && typeof payload === "object" ? (payload as Record<string, unknown>) : {}) as {
      error?: { code?: string; message?: string; details?: unknown };
      detail?: unknown;
    };
    const code = env.error?.code || `HTTP_${res.status}`;
    let message = env.error?.message || (typeof env.detail === "string" ? env.detail : res.statusText);
    if (code === "VALIDATION_ERROR" && Array.isArray(env.error?.details)) {
      const first = (env.error!.details as { msg?: string; loc?: unknown[] }[])[0];
      if (first?.msg) message = `${first.loc?.slice(-1)[0] ?? "field"}: ${first.msg}`;
    }
    if (res.status === 401 && typeof window !== "undefined") {
      window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    throw new ApiError(res.status, code, message || "Something went wrong", res.headers, env.error?.details);
  }

  return { data: payload as T, headers: res.headers };
}

export async function api<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  return (await apiRaw<T>(path, opts)).data;
}

/** Download a file (e.g. a CSV template) with auth */
export async function downloadFile(path: string, query: Query, filename: string) {
  const token = getToken();
  const res = await fetch(`${API_URL}/api${path}${buildQuery(query)}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) throw new ApiError(res.status, `HTTP_${res.status}`, "Download failed");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
