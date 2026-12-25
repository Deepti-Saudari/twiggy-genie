"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from "react";
import {
  APIError,
  fetchCart,
  fetchConversationDetail,
  fetchConversations,
  streamChatMessage,
} from "@/lib/api";
import {
  applySSEEvent,
  createInitialTurnState,
  extractLatestPreviewFromMessages,
  extractLatestTrackedOrderFromMessages,
} from "@/lib/chatState";
import {
  formatDietLabel,
  formatINR,
  type CartSnapshot,
  type ChatMessage,
  type ConversationSummary,
  type OrderPreviewPayload,
  type ToolTrace,
  type TrackedOrder,
  type UserProfile,
} from "@/lib/types";
import { CartPanel } from "./CartPanel";
import { OrderPreviewCard } from "./OrderPreviewCard";
import { OrderTrackerCard } from "./OrderTrackerCard";
import { ProfileModal } from "./ProfileModal";
import { ToolActivityList } from "./ToolActivityList";

interface GenieWorkspaceProps {
  token: string;
  user: UserProfile;
  onUserUpdated: (updated: UserProfile) => void;
  onLogout: () => void;
}

const STARTER_PROMPTS = [
  "Find me a vegetarian restaurant in Hyderabad under ₹500.",
  "Show me Jain-friendly options with no gluten.",
  "I want something spicy under ₹300, no peanuts.",
  "Show my current cart.",
];

export function GenieWorkspace({
  token,
  user,
  onUserUpdated,
  onLogout,
}: GenieWorkspaceProps) {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [cart, setCart] = useState<CartSnapshot | null>(null);
  const [orderPreview, setOrderPreview] = useState<OrderPreviewPayload | null>(null);
  const [trackedOrder, setTrackedOrder] = useState<TrackedOrder | null>(null);
  const [orderLastCheckedAt, setOrderLastCheckedAt] = useState<string | null>(null);
  const [orderStatusUnchanged, setOrderStatusUnchanged] = useState<boolean | null>(null);

  const [input, setInput] = useState("");
  const [isStreaming, setIsStreaming] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [profileOpen, setProfileOpen] = useState(false);
  const [mobilePane, setMobilePane] = useState<"chat" | "side">("chat");
  const [sidebarOpen, setSidebarOpen] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const sendingRef = useRef(false);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const inputRef = useRef<HTMLTextAreaElement | null>(null);

  const refreshSidebarAndCart = useCallback(async () => {
    try {
      const [convRes, cartRes] = await Promise.all([
        fetchConversations(token),
        fetchCart(token),
      ]);
      setConversations(convRes.items);
      setCart(cartRes);
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        onLogout();
      }
    }
  }, [token, onLogout]);

  useEffect(() => {
    void refreshSidebarAndCart();
  }, [refreshSidebarAndCart]);

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, orderPreview, isStreaming]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  async function selectConversation(conversationId: string) {
    if (isStreaming) return;
    setErrorBanner(null);
    setSidebarOpen(false);
    try {
      const detail = await fetchConversationDetail(token, conversationId);
      const loadedMessages: ChatMessage[] = detail.messages.map((m) => ({
        id: m.id,
        role: m.role === "user" || m.role === "assistant" ? m.role : "tool",
        content: m.content,
        tool_traces: m.tool_traces ?? [],
        created_at: m.created_at,
      }));
      setActiveConvId(detail.id);
      setMessages(loadedMessages);
      setOrderPreview(extractLatestPreviewFromMessages(loadedMessages));
      const recoveredOrder = extractLatestTrackedOrderFromMessages(loadedMessages);
      setTrackedOrder(recoveredOrder);
      setOrderLastCheckedAt(recoveredOrder?.updated_at ?? null);
      setOrderStatusUnchanged(null);
      const latestCart = await fetchCart(token);
      setCart(latestCart);
      setMobilePane("chat");
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        onLogout();
        return;
      }
      setErrorBanner(
        err instanceof Error ? err.message : "Could not load conversation.",
      );
    }
  }

  function startNewConversation() {
    if (isStreaming) return;
    setActiveConvId(null);
    setMessages([]);
    setOrderPreview(null);
    setOrderStatusUnchanged(null);
    setErrorBanner(null);
    setSidebarOpen(false);
    setMobilePane("chat");
    inputRef.current?.focus();
  }

  async function sendMessage(
    rawText: string,
    options?: { confirmationId?: string | null; trackOrderId?: string | null },
  ) {
    const text = rawText.trim();
    if (!text || isStreaming || sendingRef.current) return;

    sendingRef.current = true;
    setErrorBanner(null);
    setInput("");
    setMobilePane("chat");

    const userMsg: ChatMessage = {
      id: `user-${Date.now()}`,
      role: "user",
      content: text,
      tool_traces: [],
      created_at: new Date().toISOString(),
    };
    const tempAssistantId = `assistant-${Date.now()}`;
    let turnState = createInitialTurnState(
      tempAssistantId,
      activeConvId,
      cart,
      orderPreview,
      trackedOrder,
      orderLastCheckedAt,
    );

    setMessages((prev) => [...prev, userMsg, turnState.assistantMessage]);
    setIsStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChatMessage({
        token,
        message: text,
        conversationId: activeConvId,
        confirmationId: options?.confirmationId ?? null,
        trackOrderId: options?.trackOrderId ?? null,
        signal: controller.signal,
        onEvent: (evt) => {
          turnState = applySSEEvent(turnState, evt);
          if (turnState.conversationId) {
            setActiveConvId(turnState.conversationId);
          }
          setCart(turnState.cart);
          setOrderPreview(turnState.orderPreview);
          setTrackedOrder(turnState.trackedOrder);
          setOrderLastCheckedAt(turnState.orderLastCheckedAt);
          setOrderStatusUnchanged(turnState.orderStatusUnchanged);
          if (turnState.error) {
            setErrorBanner(`${turnState.error.message} (${turnState.error.error_code})`);
          }
          setMessages((prev) => {
            const copy = [...prev];
            const idx = copy.findIndex(
              (m) => m.id === tempAssistantId || m.id === turnState.assistantMessage.id,
            );
            if (idx >= 0) {
              copy[idx] = turnState.assistantMessage;
            } else {
              copy.push(turnState.assistantMessage);
            }
            return copy;
          });
        },
      });
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        onLogout();
        return;
      }
      if (err instanceof APIError && err.errorCode === "ABORTED") {
        setErrorBanner("Response stopped.");
      } else {
        setErrorBanner(
          err instanceof Error
            ? err.message
            : "Connection interrupted while waiting for Genie.",
        );
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === tempAssistantId || m.id === turnState.assistantMessage.id
            ? { ...m, isStreaming: false }
            : m,
        ),
      );
    } finally {
      abortRef.current = null;
      sendingRef.current = false;
      setIsStreaming(false);
      // Remove completely empty assistant placeholder if an error stopped output before any text/tools.
      setMessages((prev) =>
        prev.filter(
          (m) =>
            !(
              (m.id === tempAssistantId || m.id === turnState.assistantMessage.id) &&
              !m.content &&
              m.tool_traces.length === 0
            ),
        ),
      );
      void refreshSidebarAndCart();
    }
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    void sendMessage(input);
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void sendMessage(input);
    }
  }

  const latestTraces: ToolTrace[] =
    [...messages]
      .reverse()
      .find((m) => m.role === "assistant" && m.tool_traces.length > 0)?.tool_traces ?? [];

  return (
    <div className="workspace">
      <header className="topbar">
        <div className="topbar-left">
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setSidebarOpen((prev) => !prev)}
            aria-label="Toggle conversations"
          >
            ☰
          </button>
          <div className="brand-mark topbar-brand">
            <span className="brand-dot" style={{ width: 28, height: 28, fontSize: "0.95rem" }}>
              T
            </span>
            <span>Twiggy Genie</span>
          </div>
        </div>

        <div className="topbar-right">
          <span className="badge badge-veg topbar-badge" title="Saved diet">
            {formatDietLabel(user.diet)}
          </span>
          {user.allergens.length > 0 && (
            <span className="badge badge-error topbar-badge" title="Restricted allergens">
              No {user.allergens.join(", ")}
            </span>
          )}
          <button
            type="button"
            className="profile-pill"
            onClick={() => setProfileOpen(true)}
          >
            <span className="profile-name">{user.name}</span>
            <span className="profile-meta">
              {user.city}
              {user.budget !== null ? ` · ${formatINR(user.budget)}` : ""}
            </span>
          </button>
        </div>
      </header>

      <div className="mobile-tabs">
        <button
          type="button"
          className={`btn btn-sm ${mobilePane === "chat" ? "btn-primary" : "btn-secondary"}`}
          style={{ flex: 1 }}
          onClick={() => setMobilePane("chat")}
        >
          Chat
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mobilePane === "side" ? "btn-primary" : "btn-secondary"}`}
          style={{ flex: 1 }}
          onClick={() => setMobilePane("side")}
        >
          Cart ({cart?.item_count ?? 0}) &amp; Tracking
        </button>
      </div>

      <div className="workspace-grid">
        <aside className={`sidebar ${sidebarOpen ? "mobile-open" : ""}`}>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            style={{ width: "100%" }}
            onClick={startNewConversation}
            disabled={isStreaming}
          >
            + New Order Chat
          </button>
          <div style={{ fontSize: "0.75rem", fontWeight: 700, color: "var(--ink-muted)", marginTop: 4 }}>
            CONVERSATIONS
          </div>
          <div className="conv-list">
            {conversations.length === 0 ? (
              <div style={{ fontSize: "0.82rem", color: "var(--ink-muted)", padding: "6px 2px" }}>
                No conversations yet.
              </div>
            ) : (
              conversations.map((conv) => (
                <button
                  key={conv.id}
                  type="button"
                  className={`conv-item ${conv.id === activeConvId ? "active" : ""}`}
                  onClick={() => void selectConversation(conv.id)}
                >
                  <span className="conv-title">{conv.title || "Untitled order"}</span>
                  <span className="conv-meta">
                    {new Date(conv.updated_at).toLocaleString([], {
                      month: "short",
                      day: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                </button>
              ))
            )}
          </div>
        </aside>

        <main className={`chat-pane ${mobilePane === "side" ? "mobile-hidden" : ""}`}>
          <div className="chat-scroll" ref={scrollRef}>
            {errorBanner && (
              <div className="alert alert-error" role="alert" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
                <span>{errorBanner}</span>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setErrorBanner(null)}
                >
                  Dismiss
                </button>
              </div>
            )}

            {messages.length === 0 ? (
              <div className="empty-state">
                <h2>What are you craving in {user.city}?</h2>
                <p>
                  Genie searches real menus through MCP, respects your{" "}
                  <strong>{formatDietLabel(user.diet)}</strong> profile
                  {user.allergens.length > 0
                    ? ` and avoids ${user.allergens.join(", ")}`
                    : ""}
                  , and always shows an order preview before placing anything.
                </p>
                <div className="starter-grid">
                  {STARTER_PROMPTS.map((prompt) => (
                    <button
                      key={prompt}
                      type="button"
                      className="starter-btn"
                      onClick={() => void sendMessage(prompt)}
                    >
                      {prompt}
                    </button>
                  ))}
                </div>
              </div>
            ) : (
              messages.map((msg) => (
                <div key={msg.id} className={`msg-row ${msg.role}`}>
                  <div className="msg-label">
                    <span>{msg.role === "user" ? "You" : "Genie"}</span>
                    {msg.isClarification && (
                      <span className="badge badge-warn">Needs your input</span>
                    )}
                    {msg.isStreaming && (
                      <span className="badge badge-neutral">Working...</span>
                    )}
                  </div>

                  {msg.role === "assistant" && msg.tool_traces.length > 0 && (
                    <ToolActivityList traces={msg.tool_traces} />
                  )}

                  {(msg.content || msg.isStreaming) && (
                    <div className="msg-bubble">
                      {msg.content || "Working through your request..."}
                    </div>
                  )}
                </div>
              ))
            )}

            {orderPreview && (
              <div style={{ maxWidth: 680 }}>
                <OrderPreviewCard
                  preview={orderPreview}
                  busy={isStreaming}
                  onSendAction={(text, options) => void sendMessage(text, options)}
                  onRequestChange={(draft) => {
                    setInput(draft);
                    inputRef.current?.focus();
                  }}
                />
              </div>
            )}
          </div>

          <div className="composer-wrap">
            <form className="composer-form" onSubmit={handleFormSubmit}>
              <textarea
                ref={inputRef}
                className="composer-input"
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask Genie to find restaurants, check menus, edit your cart, or track an order..."
                disabled={isStreaming}
                aria-label="Message Genie"
              />
              {isStreaming ? (
                <button
                  type="button"
                  className="btn btn-danger"
                  onClick={() => abortRef.current?.abort()}
                >
                  Stop
                </button>
              ) : (
                <button
                  type="submit"
                  className="btn btn-primary"
                  disabled={!input.trim()}
                >
                  Send
                </button>
              )}
            </form>
            <div className="composer-hint">
              <span>Press Enter to send &middot; Shift+Enter for new line</span>
              <span>Orders always require explicit preview confirmation</span>
            </div>
          </div>
        </main>

        <aside className={`right-panel ${mobilePane === "side" ? "mobile-active" : ""}`}>
          <CartPanel
            cart={cart}
            user={user}
            busy={isStreaming}
            onAskGenie={(prompt) => void sendMessage(prompt)}
          />
          <OrderTrackerCard
            order={trackedOrder}
            busy={isStreaming}
            lastCheckedAt={orderLastCheckedAt}
            statusUnchanged={orderStatusUnchanged}
            onRefreshStatus={(orderId) =>
              void sendMessage(`Track my order ${orderId}`, { trackOrderId: orderId })
            }
            onAskGenie={(prompt) => void sendMessage(prompt)}
          />
          {latestTraces.length > 0 && (
            <div className="panel-card">
              <h3>
                <span>Latest Tool Activity</span>
                <span className="badge badge-neutral">{latestTraces.length}</span>
              </h3>
              <ToolActivityList traces={latestTraces} compact />
            </div>
          )}
        </aside>
      </div>

      {profileOpen && (
        <ProfileModal
          token={token}
          user={user}
          onClose={() => setProfileOpen(false)}
          onUpdated={(updated) => onUserUpdated(updated)}
          onLogout={onLogout}
        />
      )}
    </div>
  );
}
