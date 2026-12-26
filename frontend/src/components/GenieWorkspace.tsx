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
} from "@/lib/voice";
import {
  VoiceDictationController,
  defaultDictationOptions,
  resolveSilenceMs,
  type DictationEnd,
  type DictationSnapshot,
  type Scheduler,
} from "@/lib/voiceDictation";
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

/** Silence (ms) after the last recognised words before a dictation counts as complete. */
const VOICE_SILENCE_MS = resolveSilenceMs(process.env.NEXT_PUBLIC_VOICE_SILENCE_MS);
/** Speech-recognition locale. Will follow the user's language once language selection exists. */
const VOICE_LANG = "en-IN";

const browserScheduler: Scheduler = {
  setTimeout: (fn, ms) => window.setTimeout(fn, ms),
  clearTimeout: (handle) => window.clearTimeout(handle as number),
  now: () => Date.now(),
};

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
  const [dictation, setDictation] = useState<DictationSnapshot | null>(null);
  const [voiceSupported, setVoiceSupported] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(false);
  const [liveTracking, setLiveTracking] = useState(false);
  const dictationRef = useRef<VoiceDictationController | null>(null);
  const preDictationInputRef = useRef("");
  const orderPreviewRef = useRef<OrderPreviewPayload | null>(null);
  orderPreviewRef.current = orderPreview;
  const speakRepliesRef = useRef(false);
  const trackedOrderRef = useRef<TrackedOrder | null>(null);

  const sendMessageRef = useRef<(text: string) => Promise<void>>(async () => {});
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
      // Unmount never sends a dictation.
      dictationRef.current?.dispose();
      dictationRef.current = null;
      stopSpeaking();
    };
  }, []);

  const dictationActive = dictation !== null;

  // Escape cancels an active dictation from anywhere on the page.
  useEffect(() => {
    if (!dictationActive) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        dictationRef.current?.cancel();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dictationActive]);

  function handleDictationEnd(controller: VoiceDictationController, end: DictationEnd) {
    if (dictationRef.current === controller) dictationRef.current = null;
    setDictation(null);
    const before = preDictationInputRef.current;
    switch (end.reason) {
      case "submitted":
        // sendMessage cleared the composer; give back anything typed before dictating.
        if (before.trim()) setInput(before);
        return;
      case "cancelled":
      case "empty":
        setInput(before);
        return;
      case "no_speech":
        setInput(before);
        setErrorBanner(describeRecognitionError("no-speech"));
        return;
      case "error":
      case "restart_limit": {
        // Never send on an error: hand back what was heard for review.
        if (end.keptText) setInput([before.trim(), end.keptText].filter(Boolean).join(" "));
        else setInput(before);
        const reason =
          end.reason === "error"
            ? describeRecognitionError(end.errorCode ?? "")
            : "Voice input kept stopping.";
        setErrorBanner(
          end.keptText
            ? `${reason} I kept what I heard in the message box — check it and press Send.`
            : reason,
        );
        return;
      }
    }
  }

  function startDictation() {
    if (dictationRef.current?.active || isStreaming) return;
    const Ctor = getSpeechRecognitionCtor();
    if (!Ctor) {
      setErrorBanner("Voice input isn't supported in this browser. Please type your order, or use Chrome or Edge.");
      return;
    }
    preDictationInputRef.current = input;
    const controller: VoiceDictationController = new VoiceDictationController(
      () => new Ctor(),
      browserScheduler,
      defaultDictationOptions({ lang: VOICE_LANG, silenceMs: VOICE_SILENCE_MS }),
      {
        onChange: (snapshot) => {
          if (dictationRef.current === controller) {
            setDictation(snapshot.phase === "idle" ? null : snapshot);
          }
        },
        onSubmit: (text) => {
          if (sendingRef.current) {
            // Genie is still replying (e.g. Confirm was pressed meanwhile): never drop
            // the words, and never queue them to send later.
            preDictationInputRef.current = [preDictationInputRef.current.trim(), text]
              .filter(Boolean)
              .join(" ");
            setErrorBanner("Genie is still replying. I kept what you said in the message box — press Send when ready.");
            return;
          }
          void sendMessageRef.current(text);
        },
        onEnd: (end) => handleDictationEnd(controller, end),
        isPreviewPending: () => orderPreviewRef.current !== null,
      },
    );
    dictationRef.current = controller;
    stopSpeaking();
    setErrorBanner(null);
    if (!controller.start()) {
      dictationRef.current = null;
      setDictation(null);
      setErrorBanner("Couldn't start voice input. Please try again or type your order.");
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

  sendMessageRef.current = sendMessage;

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    if (dictationRef.current?.active) {
      dictationRef.current.done();
      return;
    }
    void sendMessage(input);
  }

  function handleKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (dictationRef.current?.active) {
        dictationRef.current.done();
        return;
      }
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
            {dictation && (
              <div className="dictation-panel" role="group" aria-label="Voice dictation">
                <div className="dictation-status">
                  <span
                    className={`dictation-dot ${dictation.phase === "listening" ? "is-live" : ""}`}
                    aria-hidden="true"
                  />
                  <span>
                    {dictation.phase === "listening"
                      ? `Listening… I'll send after ${Math.round(VOICE_SILENCE_MS / 100) / 10} s of silence, or tap Done.`
                      : dictation.phase === "finishing"
                        ? "Sending…"
                        : dictation.holdReason === "preview_pending"
                          ? "An order preview is open, so nothing is sent automatically. Tap Done to send this, or Cancel."
                          : "This sounds like a confirmation. Confirmations are never sent automatically — tap Done to send it, or Cancel."}
                  </span>
                </div>
                <p className="dictation-transcript" aria-live="polite" data-testid="dictation-transcript">
                  {dictation.finalText}
                  {dictation.interimText && (
                    <span className="dictation-interim">
                      {dictation.finalText ? " " : ""}
                      {dictation.interimText}
                    </span>
                  )}
                  {!dictation.finalText && !dictation.interimText && (
                    <span className="dictation-placeholder">Start speaking — pauses are fine.</span>
                  )}
                </p>
                <div className="dictation-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => dictationRef.current?.done()}
                    disabled={
                      dictation.phase === "finishing" ||
                      !(dictation.finalText || dictation.interimText)
                    }
                    aria-label="Done speaking"
                  >
                    Done
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => dictationRef.current?.cancel()}
                    aria-label="Cancel voice input"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
            <form className="composer-form" onSubmit={handleFormSubmit}>
              <textarea
                ref={inputRef}
                className="composer-input"
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={
                  dictationActive
                    ? "Listening… your words appear above"
                    : "Ask Genie for food, edit your cart, or track an order…"
                }
                disabled={isStreaming}
                readOnly={dictationActive}
                aria-label="Message Genie"
              />
              {voiceSupported && !dictationActive && (
                <button
                  type="button"
                  className="btn btn-icon btn-secondary"
                  onClick={startDictation}
                  disabled={isStreaming}
                  aria-label="Speak your order"
                  title="Speak your order (English or Hinglish). Pauses are fine; tap Done when finished."
                >
                  🎤
                </button>
              )}
              {dictationActive ? null : isStreaming ? (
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
