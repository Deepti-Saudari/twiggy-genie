// Pure state reducer translating actual backend SSE events into UI state.
// Guaranteed free of side effects so every transition is deterministically unit-testable.

import type {
  CartSnapshot,
  ChatMessage,
  OrderPreviewPayload,
  ParsedSSEEvent,
  ToolTrace,
  TrackedOrder,
} from "./types.ts";

export interface StreamTurnState {
  conversationId: string | null;
  isNewConversation: boolean;
  assistantMessage: ChatMessage;
  cart: CartSnapshot | null;
  orderPreview: OrderPreviewPayload | null;
  trackedOrder: TrackedOrder | null;
  orderLastCheckedAt: string | null;
  orderStatusUnchanged: boolean | null;
  error: { error_code: string; message: string } | null;
  done: boolean;
  assistantMessageId: string | null;
}

export function createInitialTurnState(
  tempAssistantId: string,
  existingConversationId: string | null,
  currentCart: CartSnapshot | null,
  currentPreview: OrderPreviewPayload | null,
  currentTrackedOrder: TrackedOrder | null,
  orderLastCheckedAt: string | null = null,
): StreamTurnState {
  return {
    conversationId: existingConversationId,
    isNewConversation: false,
    assistantMessage: {
      id: tempAssistantId,
      role: "assistant",
      content: "",
      tool_traces: [],
      created_at: new Date().toISOString(),
      isStreaming: true,
    },
    cart: currentCart,
    orderPreview: currentPreview,
    trackedOrder: currentTrackedOrder,
    orderLastCheckedAt,
    orderStatusUnchanged: null,
    error: null,
    done: false,
    assistantMessageId: null,
  };
}

function isCartSnapshot(data: Record<string, unknown>): data is Record<string, unknown> & CartSnapshot {
  return Array.isArray(data.items) && typeof data.item_count === "number" && typeof data.subtotal === "number";
}

function isOrderPreview(data: Record<string, unknown>): data is Record<string, unknown> & OrderPreviewPayload {
  return (
    Array.isArray(data.items) &&
    typeof data.total === "number" &&
    typeof data.over_budget === "boolean" &&
    typeof data.requires_high_value_confirm === "boolean"
  );
}

/**
 * Tools that mean the user has moved on to a different task. After one of them succeeds,
 * an earlier preview is no longer shown as the current order summary; asking Genie to
 * preview again produces a fresh one from the backend cart.
 */
const UNRELATED_TO_PREVIEW = new Set(["search_restaurants", "get_menu", "track_order", "cancel_order"]);

/** Tools whose success means the cart changed, so any earlier preview described another cart. */
const CART_CHANGING = new Set(["add_to_cart", "place_order"]);

/**
 * True only if a preview still describes the backend cart exactly (same restaurant, same
 * dishes and quantities) and has not expired. Used whenever a preview is restored or kept
 * across a cart refresh, so the backend cart stays the source of truth.
 */
export function previewMatchesCart(
  preview: OrderPreviewPayload | null,
  cart: CartSnapshot | null,
  now: number = Date.now(),
): boolean {
  if (!preview || !cart || cart.items.length === 0) return false;
  if (preview.expires_at) {
    const expires = Date.parse(preview.expires_at);
    if (Number.isFinite(expires) && expires <= now) return false;
  }
  const cartRestaurant = cart.restaurant?.id ?? null;
  if (cartRestaurant !== null && preview.restaurant?.id && cartRestaurant !== preview.restaurant.id) {
    return false;
  }
  const key = (items: { dish_id: string; quantity: number }[]) =>
    items
      .map((i) => `${i.dish_id}x${i.quantity}`)
      .sort()
      .join(",");
  return key(preview.items) === key(cart.items);
}

const STAGE_RANK: Record<string, number> = {
  PLACED: 0,
  ACCEPTED: 1,
  PREPARING: 2,
  OUT_FOR_DELIVERY: 3,
  DELIVERED: 4,
  CANCELLED: 5,
};

function mergeTrackedOrder(
  current: TrackedOrder | null,
  incoming: TrackedOrder,
): TrackedOrder {
  // Different order -> replace immediately with the latest selected/placed order.
  if (!current || current.order_id !== incoming.order_id) {
    return incoming;
  }
  // Never regress a terminal order back to a non-terminal state.
  if (
    (current.status === "CANCELLED" || current.status === "DELIVERED") &&
    incoming.status !== current.status
  ) {
    return current;
  }
  const currentRank = STAGE_RANK[current.status] ?? -1;
  const incomingRank = STAGE_RANK[incoming.status] ?? -1;
  if (incomingRank < currentRank) {
    return current;
  }
  if (incomingRank === currentRank && current.updated_at && incoming.updated_at) {
    const curMs = Date.parse(current.updated_at);
    const incMs = Date.parse(incoming.updated_at);
    if (Number.isFinite(curMs) && Number.isFinite(incMs) && incMs < curMs) {
      return current;
    }
  }
  return incoming;
}

function extractOrderFromCancelError(
  payload: Record<string, unknown>,
): TrackedOrder | null {
  const details = payload.details;
  if (!details || typeof details !== "object" || Array.isArray(details)) {
    return null;
  }
  const orderObj = (details as Record<string, unknown>).order;
  if (
    orderObj &&
    typeof orderObj === "object" &&
    !Array.isArray(orderObj) &&
    isTrackedOrder(orderObj as Record<string, unknown>)
  ) {
    return orderObj as TrackedOrder;
  }
  return null;
}

function isTrackedOrder(data: Record<string, unknown>): data is Record<string, unknown> & TrackedOrder {
  return (
    typeof data.order_id === "string" &&
    typeof data.status === "string" &&
    Array.isArray(data.timeline)
  );
}

export function applySSEEvent(
  state: StreamTurnState,
  event: ParsedSSEEvent,
): StreamTurnState {
  const { event: name, data } = event;

  switch (name) {
    case "conversation": {
      const conversationId =
        typeof data.conversation_id === "string" ? data.conversation_id : state.conversationId;
      return {
        ...state,
        conversationId,
        isNewConversation: Boolean(data.is_new),
      };
    }

    case "tool_call": {
      const trace: ToolTrace = {
        step: typeof data.step === "number" ? data.step : state.assistantMessage.tool_traces.length + 1,
        tool_name: typeof data.tool_name === "string" ? data.tool_name : "unknown_tool",
        arguments:
          data.arguments && typeof data.arguments === "object" && !Array.isArray(data.arguments)
            ? (data.arguments as Record<string, unknown>)
            : {},
        status: "running",
      };
      return {
        ...state,
        assistantMessage: {
          ...state.assistantMessage,
          tool_traces: [...state.assistantMessage.tool_traces, trace],
        },
      };
    }

    case "tool_result": {
      const toolName = typeof data.tool_name === "string" ? data.tool_name : "unknown_tool";
      const step = typeof data.step === "number" ? data.step : 0;
      const isError = Boolean(data.is_error);
      const summary = typeof data.summary === "string" ? data.summary : "";
      const payload =
        data.data && typeof data.data === "object" && !Array.isArray(data.data)
          ? (data.data as Record<string, unknown>)
          : undefined;

      // Update the matching running trace (last matching step + tool_name); append if missing.
      const nextTraces = [...state.assistantMessage.tool_traces];
      let matchedIndex = -1;
      for (let i = nextTraces.length - 1; i >= 0; i -= 1) {
        if (
          nextTraces[i].tool_name === toolName &&
          nextTraces[i].status === "running" &&
          (step === 0 || nextTraces[i].step === step)
        ) {
          matchedIndex = i;
          break;
        }
      }

      const updatedTrace: ToolTrace = {
        step: step || (matchedIndex >= 0 ? nextTraces[matchedIndex].step : nextTraces.length + 1),
        tool_name: toolName,
        arguments: matchedIndex >= 0 ? nextTraces[matchedIndex].arguments : undefined,
        status: isError ? "error" : "success",
        is_error: isError,
        summary,
        data: payload,
      };

      if (matchedIndex >= 0) {
        nextTraces[matchedIndex] = updatedTrace;
      } else {
        nextTraces.push(updatedTrace);
      }

      let nextCart = state.cart;
      let nextPreview = state.orderPreview;
      let nextTrackedOrder = state.trackedOrder;
      let nextOrderLastCheckedAt = state.orderLastCheckedAt;
      let nextOrderStatusUnchanged = state.orderStatusUnchanged;

      if (!isError && UNRELATED_TO_PREVIEW.has(toolName)) {
        // The user moved on to another task: the old preview is no longer the current summary.
        nextPreview = null;
      }

      if (!isError && payload) {
        if (toolName === "view_cart" || toolName === "add_to_cart") {
          if (isCartSnapshot(payload)) {
            nextCart = payload;
          }
          if (toolName === "add_to_cart") {
            // Cart changed -> invalidate any previously displayed preview immediately.
            nextPreview = null;
          }
        } else if (toolName === "place_order") {
          nextPreview = null;
          nextCart = {
            items: [],
            item_count: 0,
            subtotal: 0,
            restaurant: null,
          };
          if (isTrackedOrder(payload)) {
            nextTrackedOrder = mergeTrackedOrder(nextTrackedOrder, payload);
            nextOrderLastCheckedAt = new Date().toISOString();
            nextOrderStatusUnchanged = false;
          }
        } else if (toolName === "track_order" || toolName === "cancel_order") {
          if (isTrackedOrder(payload)) {
            const prevSameOrder =
              nextTrackedOrder && nextTrackedOrder.order_id === payload.order_id
                ? nextTrackedOrder
                : null;
            nextTrackedOrder = mergeTrackedOrder(nextTrackedOrder, payload);
            nextOrderLastCheckedAt = new Date().toISOString();
            nextOrderStatusUnchanged = prevSameOrder
              ? prevSameOrder.status === nextTrackedOrder.status
              : false;
          }
        }
      } else if (isError && toolName === "place_order" && payload) {
        const errCode = typeof payload.error_code === "string" ? payload.error_code : "";
        if (
          errCode === "CONFIRMATION_EXPIRED" ||
          errCode === "CONFIRMATION_INVALID" ||
          errCode === "CONFIRMATION_ALREADY_USED" ||
          errCode === "CONFIRMATION_MISMATCH"
        ) {
          // Clear dead preview so user sees they must generate a fresh preview.
          nextPreview = null;
        }
      } else if (isError && toolName === "cancel_order" && payload) {
        // Backend includes the authoritative latest order snapshot on NOT_CANCELLABLE.
        const latestOrder = extractOrderFromCancelError(payload);
        if (latestOrder) {
          const prevSameOrder =
            nextTrackedOrder && nextTrackedOrder.order_id === latestOrder.order_id
              ? nextTrackedOrder
              : null;
          nextTrackedOrder = mergeTrackedOrder(nextTrackedOrder, latestOrder);
          nextOrderLastCheckedAt = new Date().toISOString();
          nextOrderStatusUnchanged = prevSameOrder
            ? prevSameOrder.status === nextTrackedOrder.status
            : false;
        }
      }

      return {
        ...state,
        assistantMessage: {
          ...state.assistantMessage,
          tool_traces: nextTraces,
        },
        cart: nextCart,
        orderPreview: nextPreview,
        trackedOrder: nextTrackedOrder,
        orderLastCheckedAt: nextOrderLastCheckedAt,
        orderStatusUnchanged: nextOrderStatusUnchanged,
      };
    }

    case "cart_updated": {
      if (isCartSnapshot(data)) {
        // The backend only sends this after the cart really changed, which invalidated
        // every earlier confirmation ID; drop the preview so it cannot be acted on.
        return {
          ...state,
          cart: data,
          orderPreview: null,
        };
      }
      return state;
    }

    case "order_preview": {
      if (isOrderPreview(data)) {
        return {
          ...state,
          orderPreview: data,
        };
      }
      return state;
    }

    case "clarification": {
      return {
        ...state,
        assistantMessage: {
          ...state.assistantMessage,
          isClarification: true,
        },
      };
    }

    case "token": {
      const chunk = typeof data.text === "string" ? data.text : "";
      if (!chunk) {
        return state;
      }
      return {
        ...state,
        assistantMessage: {
          ...state.assistantMessage,
          content: state.assistantMessage.content + chunk,
        },
      };
    }

    case "done": {
      const messageId =
        typeof data.assistant_message_id === "string" ? data.assistant_message_id : null;
      return {
        ...state,
        done: true,
        assistantMessageId: messageId,
        assistantMessage: {
          ...state.assistantMessage,
          id: messageId ?? state.assistantMessage.id,
          isStreaming: false,
        },
      };
    }

    case "error": {
      const errCode =
        typeof data.error_code === "string" ? data.error_code : "UNKNOWN_ERROR";
      const errMsg =
        typeof data.message === "string"
          ? data.message
          : "Something went wrong while talking to Genie.";
      return {
        ...state,
        error: { error_code: errCode, message: errMsg },
        assistantMessage: {
          ...state.assistantMessage,
          isStreaming: false,
        },
      };
    }

    default:
      return state;
  }
}

/**
 * The preview that was current at the end of a saved conversation, by the same rules the
 * live reducer uses. History cannot see cart changes made outside the chat (cart buttons,
 * another conversation, MCP), so callers must also check it with `previewMatchesCart`
 * against the backend cart before showing it.
 */
export function extractLatestPreviewFromMessages(
  messages: ChatMessage[],
): OrderPreviewPayload | null {
  let latest: OrderPreviewPayload | null = null;
  for (const msg of messages) {
    if (msg.role !== "assistant") continue;
    for (const trace of msg.tool_traces ?? []) {
      if (trace.is_error || !trace.data) continue;
      if (CART_CHANGING.has(trace.tool_name) || UNRELATED_TO_PREVIEW.has(trace.tool_name)) {
        latest = null;
      } else if (trace.tool_name === "preview_order" && isOrderPreview(trace.data)) {
        latest = trace.data;
      }
    }
  }
  return latest;
}

/** Id of the assistant message that produced the latest successful preview (where its card belongs). */
export function findPreviewOwnerId(messages: ChatMessage[]): string | null {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    const msg = messages[i];
    if (msg.role !== "assistant") continue;
    if ((msg.tool_traces ?? []).some((t) => t.tool_name === "preview_order" && !t.is_error && t.status !== "error")) {
      return msg.id;
    }
  }
  return null;
}

export function extractLatestTrackedOrderFromMessages(
  messages: ChatMessage[],
): TrackedOrder | null {
  let latest: TrackedOrder | null = null;
  for (const msg of messages) {
    if (msg.role !== "assistant") continue;
    for (const trace of msg.tool_traces ?? []) {
      if (!trace.data) continue;
      if (
        !trace.is_error &&
        (trace.tool_name === "place_order" ||
          trace.tool_name === "track_order" ||
          trace.tool_name === "cancel_order") &&
        isTrackedOrder(trace.data)
      ) {
        latest = mergeTrackedOrder(latest, trace.data);
      } else if (trace.is_error && trace.tool_name === "cancel_order") {
        const synced = extractOrderFromCancelError(trace.data);
        if (synced) {
          latest = mergeTrackedOrder(latest, synced);
        }
      }
    }
  }
  return latest;
}
