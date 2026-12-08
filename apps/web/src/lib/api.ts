/** Fetch client for the Opsdesk API. Adds the session token and the active company to every request. */

const BASE = "/api/v1";

/** A failed request. `message` is written for people and safe to show; `code` is for branching. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

type TokenSource = () => Promise<string | null>;

let tokenSource: TokenSource = async () => null;
let companyId: string | null = null;

/** Where the client gets the session token. Set once by the sign-in layer. */
export function setTokenSource(source: TokenSource) {
  tokenSource = source;
}

/** The company sent as `X-Company-ID`. Null for requests that are not about one company. */
export function setApiCompany(id: string | null) {
  companyId = id;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH" | "PUT" | "DELETE";
  body?: unknown;
  signal?: AbortSignal;
}

const FALLBACK: Record<number, string> = {
  401: "Your session ended. Sign in again.",
  403: "Your role does not allow this.",
  404: "We couldn't find that. It may have been removed.",
  429: "Too many requests. Wait a moment and try again.",
};

interface Problem {
  type?: string;
  title?: string;
  detail?: string;
}

async function toError(response: Response): Promise<ApiError> {
  let problem: Problem = {};
  try {
    problem = (await response.json()) as Problem;
  } catch {
    // Not JSON (a proxy error page, an empty body): fall back to the status.
  }
  const code = problem.type?.split("/").pop() || `http-${response.status}`;
  const message = problem.detail || FALLBACK[response.status] || "The server had a problem. Try again in a moment.";
  return new ApiError(response.status, code, message);
}

export async function api<T>(path: string, { method = "GET", body, signal }: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  const token = await tokenSource();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (companyId) headers["X-Company-ID"] = companyId;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, "network", "We couldn't reach the server. Check your connection and try again.");
  }
  if (!response.ok) throw await toError(response);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** The text to show for any thrown value. */
export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : "Something unexpected happened. Reload the page and try again.";
}
