import type {
  AuthResponse,
  InvitePayload,
  ManagedDataSource,
  MetaResponse,
  SecureDashboardResponse,
  TenantUser,
  User,
} from "@/lib/types";

const API_BASE_URL = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }

  /** The session is missing, expired or no longer valid. */
  get isUnauthorized(): boolean {
    return this.status === 401;
  }
}

function detailFrom(body: unknown, status: number): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    // FastAPI validation errors: [{ loc, msg, ... }]
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((item) => (item && typeof item === "object" && "msg" in item ? String(item.msg) : String(item)))
        .join("; ");
    }
  }
  if (status === 429) return "Too many requests. Please wait a moment and try again.";
  return `Request failed with status ${status}`;
}

async function request<T>(path: string, options: RequestInit & { token?: string } = {}): Promise<T> {
  const { token, headers, ...init } = options;
  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...headers,
      },
    });
  } catch {
    throw new ApiError("The API is unreachable. Check that the backend is running.", 0);
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const retryAfter = Number(response.headers.get("Retry-After"));
    throw new ApiError(detailFrom(body, response.status), response.status, Number.isFinite(retryAfter) ? retryAfter : null);
  }
  return response.json() as Promise<T>;
}

const post = (body: unknown, token?: string): RequestInit & { token?: string } => ({
  method: "POST",
  body: JSON.stringify(body),
  token,
});

export const api = {
  meta: () => request<MetaResponse>("/api/meta"),
  login: (email: string, password: string) => request<AuthResponse>("/api/auth/login", post({ email, password })),
  register: (companyName: string, displayName: string, email: string, password: string) =>
    request<AuthResponse>(
      "/api/auth/register",
      post({ company_name: companyName, display_name: displayName, email, password }),
    ),
  me: (token: string) => request<User>("/api/auth/me", { token }),
  users: (token: string) => request<TenantUser[]>("/api/admin/users", { token }),
  invite: (token: string, payload: InvitePayload) => request<{ status: string }>("/api/admin/users", post(payload, token)),
  managedDataSource: (token: string) => request<ManagedDataSource>("/api/admin/data-source", { token }),
  secureQuery: (token: string, prompt: string) =>
    request<SecureDashboardResponse>("/api/secure/query", post({ prompt }, token)),
};

export function errorMessage(reason: unknown, fallback: string): string {
  return reason instanceof Error ? reason.message : fallback;
}
