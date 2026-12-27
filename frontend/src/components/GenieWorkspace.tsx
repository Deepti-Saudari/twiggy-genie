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
  cancelOrderWithConsent,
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
  findPreviewOwnerId,
  previewMatchesCart,
} from "@/lib/chatState";
import {
  TOOL_ACTIVITY_LABELS,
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
import { DiscoverHome } from "./DiscoverHome";
import { GenieMark, GenieWordmark } from "./GenieMark";
import { ArrowIcon, BagIcon, CrossIcon, MenuIcon, MicIcon } from "./Icons";
import { OrderPreviewCard } from "./OrderPreviewCard";
import { ResultCards } from "./ResultCards";
import { OrderTrackerCard } from "./OrderTrackerCard";
import { ProfileModal } from "./ProfileModal";
import { ToolActivityList, type ToolTiming } from "./ToolActivityList";
import { guardrailNotes } from "@/lib/guardrails";

/** Below this width the conversations sidebar is an overlay drawer (matches globals.css). */
const DRAWER_QUERY = "(max-width: 1080px)";

/** Status line while Genie works, from the tool that is actually running. */
const AGENT_STATUS: Record<string, string> = {
  search_restaurants: "Searching menus",
  get_menu: "Reading the menu",
  add_to_cart: "Updating your cart",
  preview_order: "Preparing your preview",
};

interface GenieWorkspaceProps {
  token: string;
  user: UserProfile;
  onUserUpdated: (updated: UserProfile) => void;
  onLogout: () => void;
}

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
  // Desktop: the sidebar is a grid column that the menu button collapses / expands.
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  // Narrow screens: the sidebar is an overlay drawer (sidebarOpen).
  const [isDrawerMode, setIsDrawerMode] = useState(false);
  // True when the header nav does not fit; its links then live in the sidebar / drawer.
  const [navCollapsed, setNavCollapsed] = useState(false);
  const navRef = useRef<HTMLElement | null>(null);
  const sidebarToggleRef = useRef<HTMLButtonElement | null>(null);
  const sidebarCloseRef = useRef<HTMLButtonElement | null>(null);
  const [suggestions, setSuggestions] = useState<SuggestionsResponse | null>(null);
  const [dictation, setDictation] = useState<DictationSnapshot | null>(null);
  const [voiceSupported, setVoiceSupported] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(false);
  const [liveTracking, setLiveTracking] = useState(false);
  /** Presentation only: which view the centre pane shows when a conversation exists. */
  const [view, setView] = useState<"discover" | "chat">("discover");
  // Desktop only: the cart & tracking column can be folded away so the conversation has room.
  const [panelOpen, setPanelOpen] = useState(true);
  // Mirrors the browser's own speechSynthesis state while "Read replies aloud" is on (display only).
  const [ttsSpeaking, setTtsSpeaking] = useState(false);
  const viewMountedRef = useRef(false);
  // Presentation only: arrival times of live tool_call / tool_result events, per assistant message.
  const [toolTimings, setToolTimings] = useState<Record<string, ToolTiming[]>>({});
  // Presentation only: the server id a reply receives on "done" -> the id it streamed under, so the
  // row keeps its React key (no remount, no replayed entrance animations) and its live timings.
  const [replyKeyAlias, setReplyKeyAlias] = useState<Record<string, string>>({});
  const [cartBouncing, setCartBouncing] = useState(false);
  const [checksFlash, setChecksFlash] = useState(false);
  const prevCartCountRef = useRef<number | null>(null);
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

  // Every cart write bumps this version. A response that started before a newer write
  // finished is discarded, so an older snapshot can never overwrite newer cart state.
  const cartVersionRef = useRef(0);
  const commitCart = useCallback((next: CartSnapshot | null) => {
    cartVersionRef.current += 1;
    setCart(next);
  }, []);

  const refreshSidebarAndCart = useCallback(async () => {
    const versionAtStart = cartVersionRef.current;
    try {
      const [convRes, cartRes] = await Promise.all([
        fetchConversations(token),
        fetchCart(token),
      ]);
      setConversations(convRes.items);
      if (cartVersionRef.current !== versionAtStart) return; // a newer cart write won
      commitCart(cartRes);
      // The backend cart is the source of truth: a preview that no longer describes it
      // (cleared, edited elsewhere, or expired) stops being the current preview.
      setOrderPreview((current) => (current && !previewMatchesCart(current, cartRes) ? null : current));
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        onLogout();
      }
    }
  }, [token, onLogout, commitCart]);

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

  async function handleCancelOrder(orderId: string) {
    setErrorBanner(null);
    try {
      const cancelled = await cancelOrderWithConsent(token, orderId);
      setTrackedOrder(cancelled);
      setOrderLastCheckedAt(new Date().toISOString());
      setOrderStatusUnchanged(false);
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        onLogout();
        return;
      }
      setErrorBanner(err instanceof Error ? err.message : "Could not cancel the order.");
      // Show the authoritative status (e.g. it moved past PREPARING meanwhile).
      void sendMessage(`Track my order ${orderId}`, { trackOrderId: orderId });
    }
  }

  async function handleCartMutation(
    action: () => Promise<CartSnapshot>,
    invalidatesPreview = true,
  ) {
    setErrorBanner(null);
    try {
      const updated = await action();
      commitCart(updated);
      // Any cart change invalidates an existing preview; the backend has already
      // invalidated its confirmation ID in the same transaction.
      if (invalidatesPreview) setOrderPreview(null);
      else setOrderPreview((current) => (current && !previewMatchesCart(current, updated) ? null : current));
    } catch (err) {
      if (err instanceof APIError && err.status === 401) {
        onLogout();
        return;
      }
      setErrorBanner(err instanceof Error ? err.message : "Could not update your cart.");
      const versionAtStart = cartVersionRef.current;
      try {
        const latest = await fetchCart(token);
        if (cartVersionRef.current === versionAtStart) commitCart(latest);
      } catch {
        // keep last known cart
      }
    }
  }

  const discoverShowing = messages.length === 0 || view === "discover";

  useEffect(() => {
    // Follow the newest message in the conversation; Discover always opens at the top.
    if (scrollRef.current && !discoverShowing) {
      scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
    }
  }, [messages, orderPreview, isStreaming, discoverShowing]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  // Any message being sent, or a past conversation being opened, shows the conversation.
  useEffect(() => {
    if (isStreaming) setView("chat");
  }, [isStreaming]);
  useEffect(() => {
    if (activeConvId) setView("chat");
  }, [activeConvId]);

  // Presentation only: a short fade-and-rise whenever the main view changes.
  useEffect(() => {
    if (!viewMountedRef.current) {
      viewMountedRef.current = true;
      return;
    }
    const el = scrollRef.current;
    if (!el || typeof el.animate !== "function") return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    el.animate(
      [
        { opacity: 0, transform: "translateY(16px)" },
        { opacity: 1, transform: "none" },
      ],
      { duration: 260, easing: "cubic-bezier(0.16, 1, 0.3, 1)" },
    );
  }, [discoverShowing, activeConvId]);

  // Presentation only: reflect whether the browser is currently reading a reply aloud.
  useEffect(() => {
    if (!speakReplies || typeof window === "undefined" || !("speechSynthesis" in window)) {
      setTtsSpeaking(false);
      return;
    }
    const id = window.setInterval(() => setTtsSpeaking(window.speechSynthesis.speaking), 350);
    return () => {
      window.clearInterval(id);
      setTtsSpeaking(false);
    };
  }, [speakReplies]);

  function scrollToTop() {
    if (scrollRef.current) scrollRef.current.scrollTop = 0;
  }

  function goDiscover() {
    setView("discover");
    setMobilePane("chat");
    setSidebarOpen(false);
    window.requestAnimationFrame(scrollToTop);
  }

  function goChat() {
    setView("chat");
    setMobilePane("chat");
    setSidebarOpen(false);
    window.requestAnimationFrame(() => inputRef.current?.focus());
  }

  function goOrders() {
    setSidebarOpen(false);
    setPanelOpen(true);
    setMobilePane("side");
    window.requestAnimationFrame(() => {
      const target = document.getElementById("orders-section");
      if (!target) return;
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      target.scrollIntoView({ block: "start", behavior: reduce ? "auto" : "smooth" });
      target.focus({ preventScroll: true });
    });
  }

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
      const latestCart = await fetchCart(token);
      setActiveConvId(detail.id);
      setMessages(loadedMessages);
      // A preview saved in history is restored only if it still matches the backend cart;
      // otherwise it is history, not the current order summary.
      const recoveredPreview = extractLatestPreviewFromMessages(loadedMessages);
      setOrderPreview(previewMatchesCart(recoveredPreview, latestCart) ? recoveredPreview : null);
      const recoveredOrder = extractLatestTrackedOrderFromMessages(loadedMessages);
      setTrackedOrder(recoveredOrder);
      setOrderLastCheckedAt(recoveredOrder?.updated_at ?? null);
      setOrderStatusUnchanged(null);
      commitCart(latestCart);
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
          const tracesBefore = turnState.assistantMessage.tool_traces;
          const cartBefore = turnState.cart;
          const previewBefore = turnState.orderPreview;
          turnState = applySSEEvent(turnState, evt);
          if (evt.event === "tool_call" || evt.event === "tool_result") {
            recordToolTiming(
              evt.event,
              tracesBefore,
              turnState.assistantMessage.tool_traces,
              tempAssistantId,
              turnState.assistantMessage.id,
            );
          }
          if (evt.event === "done" && turnState.assistantMessage.id !== tempAssistantId) {
            const finalId = turnState.assistantMessage.id;
            setReplyKeyAlias((prev) => ({ ...prev, [finalId]: tempAssistantId }));
            setToolTimings((prev) =>
              prev[tempAssistantId] ? { ...prev, [finalId]: prev[tempAssistantId] } : prev,
            );
          }
          if (turnState.conversationId) {
            setActiveConvId(turnState.conversationId);
          }
          // Push cart / preview only when this event changed them. Re-sending the values
          // captured at the start of the turn would overwrite newer state (for example the
          // cart being cleared from the panel while Genie was still answering).
          if (turnState.cart !== cartBefore) commitCart(turnState.cart);
          if (turnState.orderPreview !== previewBefore) setOrderPreview(turnState.orderPreview);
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

  /** Stores when a live tool call started / finished (client-observed, from real SSE events). */
  function recordToolTiming(
    kind: "tool_call" | "tool_result",
    before: ToolTrace[],
    after: ToolTrace[],
    tempId: string,
    realId: string,
  ) {
    const now = performance.now();
    // CHECKS tile flashes once when a live result carries a guardrail block or flag.
    if (
      kind === "tool_result" &&
      after.some(
        (trace, i) =>
          before[i]?.status === "running" &&
          trace.status !== "running" &&
          guardrailNotes(trace).some((n) => n.outcome !== "passed"),
      )
    ) {
      setChecksFlash(true);
    }
    setToolTimings((prev) => {
      const list = [...(prev[tempId] ?? prev[realId] ?? [])];
      if (kind === "tool_call") {
        if (after.length > before.length) list[after.length - 1] = { start: now };
      } else {
        after.forEach((trace, i) => {
          const t = list[i];
          if (before[i]?.status === "running" && trace.status !== "running" && t && t.end === undefined) {
            list[i] = { ...t, end: now };
          }
        });
      }
      return { ...prev, [tempId]: list, [realId]: list };
    });
  }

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

  const showDiscover = messages.length === 0 || view === "discover";

  const latestTraceMsg = [...messages]
    .reverse()
    .find((m) => m.role === "assistant" && m.tool_traces.length > 0);
  const latestTraces: ToolTrace[] = latestTraceMsg?.tool_traces ?? [];

  // Status line: only while a tool call is actually running in the streaming reply.
  const lastMsg = messages[messages.length - 1];
  const runningTool =
    isStreaming && lastMsg?.role === "assistant"
      ? [...lastMsg.tool_traces].reverse().find((t) => t.status === "running")
      : undefined;
  const agentStatus = runningTool
    ? AGENT_STATUS[runningTool.tool_name] ?? TOOL_ACTIVITY_LABELS[runningTool.tool_name] ?? "Working"
    : null;

  // Right-panel status tiles: derived only from state the app already holds.
  const tileEta =
    orderPreview?.eta_minutes ?? (trackedOrder && !trackedTerminal ? trackedOrder.eta_minutes : null);
  const tileBudgetLeft = user.budget !== null && cart ? user.budget - cart.subtotal : null;
  const guardNotes = messages.flatMap((m) => m.tool_traces.flatMap((t) => guardrailNotes(t)));
  const tileGuardChecks = guardNotes.length;
  // A budget warning describes one particular preview, so it is shown only while that
  // preview is current; other blocks (diet, allergen, closed) stay as the latest result.
  const blockingNotes = guardNotes.filter((n) => n.outcome !== "passed" && n.kind !== "budget");
  const activeBudgetNote =
    orderPreview?.over_budget
      ? { short: "Over budget", text: `Budget check: preview total ${formatINR(orderPreview.total)} is over your limit` }
      : null;
  const latestBlock =
    activeBudgetNote ?? (blockingNotes.length > 0 ? blockingNotes[blockingNotes.length - 1] : null);
  const previewOwnerId = orderPreview ? findPreviewOwnerId(messages) : null;

  // Only the single current preview is ever rendered (and therefore actionable).
  const renderPreviewCard = (preview: OrderPreviewPayload) => (
    <div className="preview-wrap">
      <OrderPreviewCard
        preview={preview}
        busy={isStreaming}
        onSendAction={(text, options) => void sendMessage(text, options)}
        onRequestChange={(draft) => {
          setInput(draft);
          inputRef.current?.focus();
        }}
      />
    </div>
  );
  const cartCount = cart ? cart.item_count : null;
  const dietBadgeClass =
    user.diet === "nonveg" ? "badge-nonveg" : user.diet === "egg" || user.diet === "eggetarian" ? "badge-egg" : "badge-veg";

  // Drawer vs. column sidebar follows the same breakpoint as the CSS.
  useEffect(() => {
    if (typeof window === "undefined" || !window.matchMedia) return;
    const mq = window.matchMedia(DRAWER_QUERY);
    const sync = () => {
      setIsDrawerMode(mq.matches);
      if (!mq.matches) setSidebarOpen(false); // never leave an invisible open drawer behind
    };
    sync();
    mq.addEventListener("change", sync);
    return () => mq.removeEventListener("change", sync);
  }, []);

  // Header nav collapses only when its links genuinely do not fit (content-driven, not a fixed
  // breakpoint): the nav keeps its grid column while hidden, so the measurement never oscillates.
  useEffect(() => {
    const nav = navRef.current;
    if (!nav || typeof ResizeObserver === "undefined") return;
    const check = () => setNavCollapsed(nav.scrollWidth > nav.clientWidth + 1);
    const ro = new ResizeObserver(check);
    ro.observe(nav);
    nav.querySelectorAll("a").forEach((a) => ro.observe(a));
    check();
    void document.fonts?.ready.then(check);
    return () => ro.disconnect();
  }, []);

  // Drawer: move focus in when it opens; Escape closes it and returns focus to the menu button.
  const drawerOpen = isDrawerMode && sidebarOpen;
  useEffect(() => {
    if (!drawerOpen) return;
    sidebarCloseRef.current?.focus();
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setSidebarOpen(false);
        sidebarToggleRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  function toggleSidebar() {
    if (isDrawerMode) setSidebarOpen((prev) => !prev);
    else setSidebarCollapsed((prev) => !prev);
  }

  function closeDrawer() {
    setSidebarOpen(false);
    sidebarToggleRef.current?.focus();
  }

  const sidebarExpanded = isDrawerMode ? sidebarOpen : !sidebarCollapsed;

  const renderNavLinks = () => (
    <>
      <a
        href="#discover"
        className={showDiscover ? "active" : ""}
        aria-current={showDiscover ? "page" : undefined}
        onClick={(e) => {
          e.preventDefault();
          goDiscover();
        }}
      >
        Discover
      </a>
      <a
        href="#chat"
        className={!showDiscover ? "active" : ""}
        aria-current={!showDiscover ? "page" : undefined}
        onClick={(e) => {
          e.preventDefault();
          goChat();
        }}
      >
        Chat with Genie
      </a>
      <a
        href="#orders"
        onClick={(e) => {
          e.preventDefault();
          goOrders();
        }}
      >
        Orders
      </a>
      <a
        href="#profile"
        onClick={(e) => {
          e.preventDefault();
          setSidebarOpen(false);
          setProfileOpen(true);
        }}
      >
        Profile
      </a>
    </>
  );

  // Cart pill bounces once when the real cart count changes (not on first load).
  useEffect(() => {
    const prev = prevCartCountRef.current;
    prevCartCountRef.current = cartCount;
    if (prev !== null && cartCount !== null && prev !== cartCount) setCartBouncing(true);
  }, [cartCount]);

  return (
    <div className="workspace">
      <header className={`topbar${navCollapsed ? " nav-collapsed" : ""}`}>
        <div className="topbar-left">
          <button
            ref={sidebarToggleRef}
            type="button"
            className="btn btn-ghost btn-sm icon-btn sidebar-toggle"
            onClick={toggleSidebar}
            aria-label="Toggle conversations"
            aria-expanded={sidebarExpanded}
            aria-controls="conversation-sidebar"
          >
            <MenuIcon size={19} />
          </button>
          <GenieWordmark size={30} className="topbar-brand" />
        </div>

        <nav ref={navRef} className="topnav" aria-label="Main" aria-hidden={navCollapsed || undefined}>
          {renderNavLinks()}
        </nav>

        <div className="topbar-right">
          <span className={`badge ${dietBadgeClass} topbar-badge`} title="Saved diet">
            {formatDietLabel(user.diet)}
          </span>
          {user.allergens.length > 0 && (
            <span
              className="badge badge-neutral topbar-badge topbar-allergens"
              title={`Restricted allergens: ${user.allergens.join(", ")}`}
            >
              No {user.allergens.join(", ")}
            </span>
          )}
          <button
            type="button"
            className={`panel-toggle ${panelOpen ? "is-open" : ""}${cartBouncing ? " is-bouncing" : ""}`}
            onAnimationEnd={(e) => {
              if (e.animationName === "pill-bounce") setCartBouncing(false);
            }}
            onClick={() => setPanelOpen((prev) => !prev)}
            aria-expanded={panelOpen}
            aria-controls="side-panel"
            title={panelOpen ? "Hide cart and order tracking" : "Show cart and order tracking"}
          >
            <BagIcon size={16} />
            <span className="panel-toggle-label">Cart</span>
            <span className="panel-toggle-count" key={cart?.item_count ?? 0}>
              {cart?.item_count ?? 0}
            </span>
            <span className="sr-only">{panelOpen ? " (hide panel)" : " (show panel)"}</span>
          </button>
          <button
            type="button"
            className="profile-pill"
            onClick={() => setProfileOpen(true)}
            title={user.name ? `${user.name} · ${user.city}` : user.city}
          >
            <span className="profile-avatar" aria-hidden="true">
              {(user.name || "?").trim().charAt(0).toUpperCase()}
            </span>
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
          className={`btn btn-sm ${mobilePane === "chat" && showDiscover ? "btn-primary" : "btn-secondary"}`}
          onClick={goDiscover}
        >
          Discover
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mobilePane === "chat" && !showDiscover ? "btn-primary" : "btn-secondary"}`}
          onClick={() => {
            setMobilePane("chat");
            if (messages.length > 0) setView("chat");
          }}
        >
          Chat
        </button>
        <button
          type="button"
          className={`btn btn-sm ${mobilePane === "side" ? "btn-primary" : "btn-secondary"}`}
          onClick={() => setMobilePane("side")}
        >
          Cart ({cart?.item_count ?? 0}) &amp; Tracking
        </button>
      </div>

      <div
        className={`workspace-grid ${panelOpen ? "" : "panel-collapsed"}${
          sidebarCollapsed && !isDrawerMode ? " sidebar-collapsed" : ""
        }`}
      >
        {drawerOpen && <div className="sidebar-backdrop" aria-hidden="true" onClick={closeDrawer} />}
        <aside
          id="conversation-sidebar"
          className={`sidebar ${sidebarOpen ? "mobile-open" : ""}${isDrawerMode ? " is-drawer" : ""}`}
          aria-label="Conversations"
        >
          <div className="sidebar-drawer-head">
            <span className="sidebar-drawer-title">Menu</span>
            <button
              ref={sidebarCloseRef}
              type="button"
              className="btn btn-ghost btn-sm icon-btn sidebar-close"
              onClick={closeDrawer}
              aria-label="Close conversations"
            >
              <CrossIcon size={16} />
            </button>
          </div>
          {navCollapsed && (
            <nav className="drawer-nav" aria-label="Main">
              {renderNavLinks()}
            </nav>
          )}
          <button
            type="button"
            className="btn btn-primary btn-sm"
            style={{ width: "100%" }}
            onClick={startNewConversation}
            disabled={isStreaming}
          >
            + New chat
          </button>
          <div className="sidebar-label">Conversations</div>
          <div className="conv-list">
            {conversations.length === 0 ? (
              <div className="sidebar-empty">
                No conversations yet. Your chats with Genie will appear here.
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
          <div className={`chat-scroll ${showDiscover ? "is-discover" : ""}`} ref={scrollRef}>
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

            {showDiscover ? (
              <DiscoverHome
                token={token}
                user={user}
                suggestions={suggestions}
                busy={isStreaming}
                onAsk={(prompt) => void sendMessage(prompt)}
                onFocusComposer={() => inputRef.current?.focus()}
                onAuthError={onLogout}
              />
            ) : (
              messages.map((msg) => (
                <div
                  key={replyKeyAlias[msg.id] ?? msg.id}
                  className={`msg-row ${msg.role}${msg.isStreaming ? " is-streaming" : ""}${msg.isLiveUpdate ? " is-live" : ""}`}
                >
                  <div className="msg-label">
                    {msg.role === "assistant" ? (
                      <GenieMark size={22} className={msg.isStreaming ? "is-thinking" : ""} />
                    ) : (
                      <span className="msg-avatar-user" aria-hidden="true">
                        {(user.name || "?").trim().charAt(0).toUpperCase()}
                      </span>
                    )}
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
                    <ToolActivityList traces={msg.tool_traces} timings={toolTimings[msg.id]} />
                  )}

                  {(msg.content || msg.isStreaming) && (
                    <div className={`msg-bubble ${!msg.content && msg.isStreaming ? "is-typing" : ""}`}>
                      {msg.content ? (
                        <>
                          {msg.content}
                          {msg.isStreaming && <span className="stream-caret" aria-hidden="true" />}
                        </>
                      ) : (
                        <>
                          <span className="typing-dots" aria-hidden="true">
                            <span />
                            <span />
                            <span />
                          </span>
                          Working through your request...
                        </>
                      )}
                    </div>
                  )}

                  {msg.role === "assistant" && msg.tool_traces.length > 0 && (
                    <ResultCards
                      traces={msg.tool_traces}
                      busy={isStreaming}
                      onAsk={(prompt) => void sendMessage(prompt)}
                    />
                  )}
                  {/* The current preview sits with the reply that produced it, so later,
                      unrelated replies never repeat it underneath them. */}
                  {orderPreview && msg.id === previewOwnerId && renderPreviewCard(orderPreview)}
                </div>
              ))
            )}

            {orderPreview && !showDiscover && previewOwnerId === null && renderPreviewCard(orderPreview)}
          </div>

          <div className="composer-wrap">
            {agentStatus && (
              <div className="agent-status" role="status">
                <span>{agentStatus}</span>
                <span className="agent-dots" aria-hidden="true">
                  <i />
                  <i />
                  <i />
                </span>
              </div>
            )}
            {dictation && (
              <div
                className={`dictation-panel phase-${dictation.phase} ${dictation.holdReason ? "is-held" : ""}`}
                role="group"
                aria-label="Voice dictation"
              >
                <div className="voice-visual" aria-hidden="true">
                  <span className="voice-orb">
                    <MicIcon size={20} />
                  </span>
                  <span className={`waveform ${dictation.interimText ? "is-hearing" : ""}`}>
                    {Array.from({ length: 14 }, (_, i) => (
                      <span key={i} style={{ animationDelay: `${(i % 7) * 90}ms` }} />
                    ))}
                  </span>
                </div>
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
                  className="btn btn-icon btn-secondary mic-btn"
                  onClick={startDictation}
                  disabled={isStreaming}
                  aria-label="Speak your order"
                  title="Speak your order (English or Hinglish). Pauses are fine; tap Done when finished."
                >
                  <MicIcon size={20} />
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
                  className="btn btn-primary send-btn"
                  disabled={!input.trim()}
                >
                  Send
                  <ArrowIcon size={16} />
                </button>
              )}
            </form>
            <div className="composer-hint">
              <span>Enter to send &middot; Shift+Enter for a new line</span>
              {ttsSpeaking && (
                <span className="speaking-indicator" role="status">
                  <span className="speak-bars" aria-hidden="true">
                    <i />
                    <i />
                    <i />
                    <i />
                  </span>
                  Genie is speaking
                </span>
              )}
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

        <aside
          id="side-panel"
          className={`right-panel ${mobilePane === "side" ? "mobile-active" : ""}`}
        >
          <div className="status-tiles" role="group" aria-label="Order at a glance">
            <div className="status-tile">
              <span className="status-tile-label">ETA</span>
              <span className="status-tile-value">{tileEta !== null ? `${tileEta}m` : "—"}</span>
            </div>
            <div className="status-tile is-ink">
              <span className="status-tile-label">Budget left</span>
              <span className="status-tile-value">
                {tileBudgetLeft === null
                  ? "—"
                  : tileBudgetLeft < 0
                    ? `−${formatINR(-tileBudgetLeft)}`
                    : formatINR(tileBudgetLeft)}
              </span>
            </div>
            <div
              className={`status-tile${checksFlash ? " is-flashing" : ""}`}
              onAnimationEnd={(e) => {
                if (e.animationName === "tile-flash") setChecksFlash(false);
              }}
            >
              <span className="status-tile-label">Checks</span>
              <span className="status-tile-value">{tileGuardChecks > 0 ? `✓ ${tileGuardChecks}` : "—"}</span>
              {latestBlock && (
                <span className="status-tile-note" title={latestBlock.text}>
                  {latestBlock.short}
                </span>
              )}
            </div>
          </div>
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
          <div id="orders-section" className="orders-anchor" tabIndex={-1}>
          <OrderTrackerCard
            order={trackedOrder}
            live={liveTracking}
            busy={isStreaming}
            lastCheckedAt={orderLastCheckedAt}
            statusUnchanged={orderStatusUnchanged}
            onRefreshStatus={(orderId) =>
              void sendMessage(`Track my order ${orderId}`, { trackOrderId: orderId })
            }
            onCancelOrder={handleCancelOrder}
          />
          </div>
          {latestTraces.length > 0 && (
            <details className="panel-card activity-card" open>
              <summary>
                <span>What Genie did</span>
                <span className="badge badge-neutral">{latestTraces.length}</span>
              </summary>
              <ToolActivityList
                traces={latestTraces}
                compact
                timings={latestTraceMsg ? toolTimings[latestTraceMsg.id] : undefined}
              />
            </details>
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
