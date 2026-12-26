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
  clearCart,
  fetchCart,
  fetchConversationDetail,
  fetchConversations,
  fetchSuggestions,
  removeCartItem,
  streamChatMessage,
  streamOrderEvents,
  updateCartItemQuantity,
  type SuggestionsResponse,
} from "@/lib/api";
import {
  describeRecognitionError,
  getSpeechRecognitionCtor,
  isSpeechSynthesisSupported,
  speak,
  stopSpeaking,
  type RecognitionLike,
} from "@/lib/voice";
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

const FALLBACK_PROMPTS = [
  "Something spicy under ₹300 that arrives in 30 minutes",
  "Show me top-rated restaurants near me",
  "A light lunch under ₹250",
  "Kuch spicy chahiye ₹300 ke andar",
];

const STATUS_LABELS: Record<string, string> = {
  PLACED: "placed",
  ACCEPTED: "accepted by the restaurant",
  PREPARING: "being prepared",
  OUT_FOR_DELIVERY: "out for delivery",
  DELIVERED: "delivered. Enjoy your meal!",
  CANCELLED: "cancelled",
};

const TERMINAL = new Set(["DELIVERED", "CANCELLED"]);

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
  const [suggestions, setSuggestions] = useState<SuggestionsResponse | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceSupported, setVoiceSupported] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(false);
  const [liveTracking, setLiveTracking] = useState(false);
  const recognitionRef = useRef<RecognitionLike | null>(null);
  const speakRepliesRef = useRef(false);
  const trackedOrderRef = useRef<TrackedOrder | null>(null);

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
    setVoiceSupported(getSpeechRecognitionCtor() !== null);
    setTtsSupported(isSpeechSynthesisSupported());
    fetchSuggestions(token)
      .then(setSuggestions)
      .catch(() => setSuggestions(null));
  }, [token]);

  useEffect(() => {
    speakRepliesRef.current = speakReplies;
    if (!speakReplies) stopSpeaking();
  }, [speakReplies]);

  useEffect(() => {
    trackedOrderRef.current = trackedOrder;
  }, [trackedOrder]);

  // G3: live order tracking pushed over SSE while an owned order is in flight.
  const trackedId = trackedOrder?.order_id ?? null;
  const trackedTerminal = trackedOrder ? TERMINAL.has(trackedOrder.status) : true;
  useEffect(() => {
    if (!trackedId || trackedTerminal) {
      setLiveTracking(false);
      return;
    }
    const controller = new AbortController();
    setLiveTracking(true);
    streamOrderEvents({
      token,
      orderId: trackedId,
      signal: controller.signal,
      onEvent: (evt) => {
        if (evt.event !== "status") return;
        const next = evt.data as unknown as TrackedOrder;
        const prev = trackedOrderRef.current;
        if (!next?.order_id || next.order_id !== trackedId) return;
        setTrackedOrder(next);
        setOrderLastCheckedAt(new Date().toISOString());
        setOrderStatusUnchanged(false);
        if (prev && prev.status !== next.status) {
          const note = `Update: order ${next.order_id} is ${STATUS_LABELS[next.status] ?? next.status}`;
          setMessages((msgs) => [
            ...msgs,
            {
              id: `live-${next.order_id}-${next.status}`,
              role: "assistant",
              content: note,
              tool_traces: [],
              created_at: new Date().toISOString(),
              isLiveUpdate: true,
            },
          ]);
          if (speakRepliesRef.current) speak(note);
        }
      },
    })
      .catch(() => undefined)
      .finally(() => {
        if (!controller.signal.aborted) setLiveTracking(false);
      });
    return () => controller.abort();
  }, [token, trackedId, trackedTerminal]);

  useEffect(() => {
    return () => {
      recognitionRef.current?.abort();
      stopSpeaking();
    };
  }, []);

  function toggleListening() {
    if (listening) {
      recognitionRef.current?.stop();
      return;
    }
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) return;
    const recognition = new Ctor();
    recognition.lang = "en-IN";
    recognition.interimResults = true;
    recognition.continuous = false;
    recognition.maxAlternatives = 1;
    let finalText = "";
    recognition.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i];
        if (result.isFinal) finalText += result[0].transcript;
        else interim += result[0].transcript;
      }
      setInput((finalText + interim).trim());
    };
    recognition.onerror = (event) => {
      if (event.error !== "aborted") setErrorBanner(describeRecognitionError(event.error));
    };
    recognition.onend = () => {
      setListening(false);
      recognitionRef.current = null;
      const spoken = finalText.trim();
      if (spoken) void sendMessage(spoken);
    };
    recognitionRef.current = recognition;
    stopSpeaking();
    setErrorBanner(null);
    setListening(true);
    try {
      recognition.start();
    } catch {
      setListening(false);
      recognitionRef.current = null;
    }
  }

  async function handleCartMutation(
    action: () => Promise<CartSnapshot>,
    invalidatesPreview = true,
  ) {
    setErrorBanner(null);
    try {
      const updated = await action();
      setCart(updated);
      // Any cart change invalidates an existing preview (the backend also enforces this).
      if (invalidatesPreview) setOrderPreview(null);
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        onLogout();
        return;
      }
      setErrorBanner(err instanceof Error ? err.message : "Could not update your cart.");
      try {
        setCart(await fetchCart(token));
      } catch {
        // keep last known cart
      }
    }
  }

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
      if (speakRepliesRef.current && turnState.assistantMessage.content) {
        speak(turnState.assistantMessage.content);
      }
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
            + New chat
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
                {suggestions && (
                  <p className="context-line">
                    {suggestions.meal_period.charAt(0).toUpperCase() + suggestions.meal_period.slice(1)} time in {user.city}
                    {suggestions.weather
                      ? ` · ${suggestions.weather.temperature_c}°C, ${suggestions.weather.condition}`
                      : ""}
                    {suggestions.has_order_history ? " · picks based on your past orders" : ""}
                  </p>
                )}
                <div className="starter-grid">
                  {(suggestions?.prompts?.length ? suggestions.prompts : FALLBACK_PROMPTS).map((prompt) => (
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
                    {msg.isLiveUpdate && (
                      <span className="badge badge-veg">Live update</span>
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
                placeholder={
                  listening
                    ? "Listening… speak your order"
                    : "Ask Genie for food, edit your cart, or track an order…"
                }
                disabled={isStreaming}
                aria-label="Message Genie"
              />
              {voiceSupported && (
                <button
                  type="button"
                  className={`btn btn-icon ${listening ? "btn-danger" : "btn-secondary"}`}
                  onClick={toggleListening}
                  disabled={isStreaming}
                  aria-pressed={listening}
                  aria-label={listening ? "Stop voice input" : "Speak your order"}
                  title={listening ? "Stop listening" : "Speak your order (English or Hinglish)"}
                >
                  {listening ? "■" : "🎤"}
                </button>
              )}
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
              <span>Enter to send &middot; Shift+Enter for a new line</span>
              {ttsSupported ? (
                <label className="speak-toggle">
                  <input
                    type="checkbox"
                    checked={speakReplies}
                    onChange={(e) => setSpeakReplies(e.target.checked)}
                  />
                  Read replies aloud
                </label>
              ) : (
                <span>Nothing is ordered until you confirm</span>
              )}
            </div>
          </div>
        </main>

        <aside className={`right-panel ${mobilePane === "side" ? "mobile-active" : ""}`}>
          <CartPanel
            cart={cart}
            user={user}
            busy={isStreaming}
            onAskGenie={(prompt) => void sendMessage(prompt)}
            onSetQuantity={(itemId, quantity) =>
              handleCartMutation(() => updateCartItemQuantity(token, itemId, quantity))
            }
            onRemoveItem={(itemId) => handleCartMutation(() => removeCartItem(token, itemId))}
            onClearCart={() => handleCartMutation(() => clearCart(token))}
            onRefresh={() => handleCartMutation(() => fetchCart(token), false)}
          />
          <OrderTrackerCard
            order={trackedOrder}
            live={liveTracking}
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
                <span>What Genie did</span>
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
