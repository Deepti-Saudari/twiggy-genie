// Typed REST + SSE client for the Twiggy Genie FastAPI backend.
// Browser code communicates ONLY with /api/* (never directly with /mcp or LLM keys).

import { consumeSSEStream } from "./sse.ts";
import type { RestaurantListResponse, RestaurantMenuResponse } from "./discovery.ts";
import type {
  AuthResponse,
  CartSnapshot,
  ConversationDetail,
  ConversationSummary,
  EvalProfilePayload,
  LoginPayload,
  ParsedSSEEvent,
  ProfileUpdatePayload,
  RegisterPayload,
  TrackedOrder,
  UserProfile,
} from "./types.ts";

const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000"
).replace(/\/+$/, "");

const TOKEN_STORAGE_KEY = "twiggy_genie_session_token";

export class APIError extends Error {
  status: number;
  errorCode: string;

  constructor(status: number, message: string, errorCode = "API_ERROR") {
    super(message);
    this.name = "APIError";
    this.status = status;
    this.errorCode = errorCode;
  }
}

export function loadSessionToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function saveSessionToken(token: string): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // Ignore storage quota / privacy mode failures cleanly.
  }
}

export function clearSessionToken(): void {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors cleanly.
  }
}

async function parseErrorResponse(res: Response): Promise<APIError> {
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) {
      return new APIError(res.status, body.detail.trim(), `HTTP_${res.status}`);
    }
    if (body.detail && typeof body.detail === "object" && !Array.isArray(body.detail)) {
      const detail = body.detail as { message?: string; error_code?: string };
      return new APIError(
        res.status,
        detail.message || `Request failed (${res.status}).`,
        detail.error_code || `HTTP_${res.status}`,
      );
    }
    if (Array.isArray(body.detail) && body.detail.length > 0) {
      const first = body.detail[0] as { msg?: string };
      return new APIError(
        res.status,
        first.msg || "Please check your input fields.",
        "VALIDATION_ERROR",
      );
    }
  } catch {
    // Fall through to generic error message.
  }
  return new APIError(res.status, `Request failed with status ${res.status}.`, `HTTP_${res.status}`);
}

async function apiRequest<T>(
  path: string,
  options: {
    method?: string;
    token?: string | null;
    body?: unknown;
    signal?: AbortSignal;
  } = {},
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
  };
  if (options.token) {
    headers.Authorization = `Bearer ${options.token}`;
  }
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE_URL}${path}`, {
      method: options.method ?? "GET",
      headers,
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      signal: options.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new APIError(0, "Request cancelled.", "ABORTED");
    }
    throw new APIError(
      0,
      "Unable to reach the Twiggy Genie backend. Make sure the API server is running.",
      "NETWORK_ERROR",
    );
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  return (await res.json()) as T;
}

export function registerUser(payload: RegisterPayload): Promise<AuthResponse> {
  return apiRequest<AuthResponse>("/api/auth/register", {
    method: "POST",
    body: payload,
  });
}

export function loginUser(payload: LoginPayload): Promise<AuthResponse> {
  return apiRequest<AuthResponse>("/api/auth/login", {
    method: "POST",
    body: payload,
  });
}

export function createDemoUser(payload: EvalProfilePayload): Promise<AuthResponse> {
  return apiRequest<AuthResponse>("/api/eval/token", {
    method: "POST",
    body: payload,
  });
}

export function logoutUser(token: string): Promise<{ ok: boolean; message: string }> {
  return apiRequest("/api/auth/logout", {
    method: "POST",
    token,
  });
}

export function fetchMe(token: string): Promise<UserProfile> {
  return apiRequest<UserProfile>("/api/auth/me", { token });
}

export function updateProfile(
  token: string,
  payload: ProfileUpdatePayload,
): Promise<UserProfile> {
  return apiRequest<UserProfile>("/api/profile", {
    method: "PATCH",
    token,
    body: payload,
  });
}

export function fetchCart(token: string): Promise<CartSnapshot> {
  return apiRequest<CartSnapshot>("/api/cart", { token });
}

export function fetchConversations(
  token: string,
): Promise<{ items: ConversationSummary[]; total: number }> {
  return apiRequest("/api/conversations", { token });
}

export function fetchConversationDetail(
  token: string,
  conversationId: string,
): Promise<ConversationDetail> {
  return apiRequest<ConversationDetail>(`/api/conversations/${conversationId}`, {
    token,
  });
}

export async function streamChatMessage(params: {
  token: string;
  message: string;
  conversationId: string | null;
  confirmationId?: string | null;
  trackOrderId?: string | null;
  onEvent: (event: ParsedSSEEvent) => void;
  signal?: AbortSignal;
}): Promise<void> {
  let res: Response;
  try {
    const body: Record<string, unknown> = {
      message: params.message,
      conversation_id: params.conversationId,
    };
    if (params.confirmationId) {
      body.confirmation_id = params.confirmationId;
    }
    if (params.trackOrderId) {
      body.track_order_id = params.trackOrderId;
    }
    res = await fetch(`${API_BASE_URL}/api/chat`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${params.token}`,
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      },
      body: JSON.stringify(body),
      signal: params.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") {
      throw new APIError(0, "Request cancelled.", "ABORTED");
    }
    throw new APIError(
      0,
      "Unable to connect to Genie. Please verify the backend is running.",
      "NETWORK_ERROR",
    );
  }

  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  if (!res.body) {
    throw new APIError(500, "Backend returned an empty streaming body.", "EMPTY_STREAM");
  }

  await consumeSSEStream(res.body, params.onEvent, params.signal);
}

// ---------------------------------------------------------------------------
// Direct cart controls (the same server-side guardrails apply as for Genie)
// ---------------------------------------------------------------------------

export function updateCartItemQuantity(
  token: string,
  itemId: string,
  quantity: number,
): Promise<CartSnapshot> {
  return apiRequest<CartSnapshot>(`/api/cart/items/${encodeURIComponent(itemId)}`, {
    method: "PATCH",
    token,
    body: { quantity },
  });
}

export function removeCartItem(token: string, itemId: string): Promise<CartSnapshot> {
  return apiRequest<CartSnapshot>(`/api/cart/items/${encodeURIComponent(itemId)}`, {
    method: "DELETE",
    token,
  });
}

export function clearCart(token: string): Promise<CartSnapshot> {
  return apiRequest<CartSnapshot>("/api/cart", { method: "DELETE", token });
}

export interface CancellationConsent {
  cancellation_token: string;
  order_id: string;
  order_status: string;
  expires_at: string;
  expires_in_seconds: number;
  message: string;
}

/**
 * Cancel an order with the server's two-step consent handshake. Call only after the
 * user has explicitly confirmed on screen: step 1 issues a single-use token bound to
 * this user and order (nothing is cancelled yet); step 2 cancels with that token.
 */
export async function cancelOrderWithConsent(token: string, orderId: string): Promise<TrackedOrder> {
  const path = `/api/orders/${encodeURIComponent(orderId)}`;
  const consent = await apiRequest<CancellationConsent>(`${path}/cancel-consent`, {
    method: "POST",
    token,
  });
  return apiRequest<TrackedOrder>(`${path}/cancel`, {
    method: "POST",
    token,
    body: { cancellation_token: consent.cancellation_token },
  });
}

export interface SuggestionsResponse {
  meal_period: string;
  local_time: string;
  weather: { city: string; temperature_c: number; condition: string; source: string } | null;
  theme: string | null;
  has_order_history: boolean;
  favourite_cuisines: string[];
  prompts: string[];
}

export function fetchSuggestions(token: string): Promise<SuggestionsResponse> {
  return apiRequest<SuggestionsResponse>("/api/suggestions", { token });
}

/** Read-only restaurant listing (existing GET /api/restaurants) for the Discover screen. */
export function fetchRestaurants(
  token: string,
  query: string,
  signal?: AbortSignal,
): Promise<RestaurantListResponse> {
  return apiRequest<RestaurantListResponse>(`/api/restaurants?${query}`, { token, signal });
}

/** Read-only menu (existing GET /api/restaurants/{id}/menu) for Discover's "Dishes to try". */
export function fetchRestaurantMenu(
  token: string,
  restaurantId: string,
  query: string,
  signal?: AbortSignal,
): Promise<RestaurantMenuResponse> {
  return apiRequest<RestaurantMenuResponse>(
    `/api/restaurants/${encodeURIComponent(restaurantId)}/menu?${query}`,
    { token, signal },
  );
}

/** G3: subscribe to live lifecycle pushes for one owned order (SSE over fetch). */
export async function streamOrderEvents(params: {
  token: string;
  orderId: string;
  onEvent: (event: ParsedSSEEvent) => void;
  signal: AbortSignal;
}): Promise<void> {
  let res: Response;
  try {
    res = await fetch(
      `${API_BASE_URL}/api/orders/${encodeURIComponent(params.orderId)}/events`,
      {
        headers: {
          Authorization: `Bearer ${params.token}`,
          Accept: "text/event-stream",
        },
        signal: params.signal,
      },
    );
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    throw new APIError(0, "Live tracking connection failed.", "NETWORK_ERROR");
  }
  if (!res.ok) {
    throw await parseErrorResponse(res);
  }
  if (!res.body) return;
  try {
    await consumeSSEStream(res.body, params.onEvent, params.signal);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") return;
    throw err;
  }
}
