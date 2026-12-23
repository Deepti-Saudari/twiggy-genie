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
            nextTrackedOrder = payload;
          }
        } else if (toolName === "track_order" || toolName === "cancel_order") {
          if (isTrackedOrder(payload)) {
            nextTrackedOrder = payload;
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
      };
    }

    case "cart_updated": {
      if (isCartSnapshot(data)) {
        return {
          ...state,
          cart: data,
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

export function extractLatestPreviewFromMessages(
  messages: ChatMessage[],
): OrderPreviewPayload | null {
  let latest: OrderPreviewPayload | null = null;
  for (const msg of messages) {
    if (msg.role !== "assistant") continue;
    for (const trace of msg.tool_traces ?? []) {
      if (trace.is_error || !trace.data) continue;
      if (trace.tool_name === "add_to_cart" || trace.tool_name === "place_order") {
        latest = null;
      } else if (trace.tool_name === "preview_order" && isOrderPreview(trace.data)) {
        latest = trace.data;
      }
    }
  }
  return latest;
}

export function extractLatestTrackedOrderFromMessages(
  messages: ChatMessage[],
): TrackedOrder | null {
  let latest: TrackedOrder | null = null;
  for (const msg of messages) {
    if (msg.role !== "assistant") continue;
    for (const trace of msg.tool_traces ?? []) {
      if (trace.is_error || !trace.data) continue;
      if (
        (trace.tool_name === "place_order" ||
          trace.tool_name === "track_order" ||
          trace.tool_name === "cancel_order") &&
        isTrackedOrder(trace.data)
      ) {
        latest = trace.data;
      }
    }
  }
  return latest;
}
