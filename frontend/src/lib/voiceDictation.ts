/**
 * Voice dictation controller: turns browser speech-recognition events into ONE
 * complete transcript per dictation.
 *
 * Why this exists: with `continuous = false`, Chrome ends recognition at the
 * first short pause and fires `onend`. The previous implementation treated
 * `onend` as "the user finished speaking" and sent a partial request.
 *
 * Here the app decides when speech is complete:
 * - recognition runs in continuous mode, so ordinary pauses keep listening;
 * - a configurable silence timer (default 3 s since the last recognition
 *   result) completes the dictation;
 * - Done completes it immediately; Cancel discards it;
 * - an unexpected `onend` restarts recognition and keeps the transcript;
 * - a transcript that looks like an order confirmation (or any transcript
 *   while an order preview is pending) is never sent by the silence timer:
 *   it is held until the user presses Done.
 *
 * The class has no DOM or React dependency: recognition and timers are
 * injected so it can be unit-tested with a fake recognizer and a fake clock.
 */

import type { RecognitionLike } from "./voice.ts";

export type DictationPhase = "idle" | "listening" | "held" | "finishing";

export interface DictationSnapshot {
  phase: DictationPhase;
  /** Finalised text so far (all sessions of this dictation). */
  finalText: string;
  /** Text still being recognised (may change). */
  interimText: string;
  /** Why the dictation is held instead of being sent automatically. */
  holdReason: "confirmation" | "preview_pending" | null;
}

export type DictationEndReason =
  | "submitted"
  | "cancelled"
  | "empty"
  | "no_speech"
  | "error"
  | "restart_limit";

export interface DictationEnd {
  reason: DictationEndReason;
  /** Recognition error code for reason "error". */
  errorCode?: string;
  /** Transcript kept for the user to review (never sent) on error/restart_limit. */
  keptText?: string;
}

export interface Scheduler {
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
  now(): number;
}

export interface DictationOptions {
  lang: string;
  /** Silence (ms since the last recognition result) before speech counts as complete. */
  silenceMs: number;
  /** Extra time granted once when the transcript ends with a connecting word. */
  trailingWordGraceMs: number;
  /** Give up if nothing at all is heard for this long. */
  noSpeechMs: number;
  /** How long to wait for the recognizer's final `onend` after stop(). */
  finalizeTimeoutMs: number;
  /** Unexpected recognition ends tolerated within `restartWindowMs`. */
  maxRestarts: number;
  restartWindowMs: number;
}

export interface DictationCallbacks {
  onChange(snapshot: DictationSnapshot): void;
  /** Called at most once per dictation with the complete transcript. */
  onSubmit(text: string): void;
  onEnd(end: DictationEnd): void;
  /** True when silence must not send automatically (e.g. an order preview is pending). */
  isPreviewPending(): boolean;
}

export const DEFAULT_SILENCE_MS = 3000;
export const MIN_SILENCE_MS = 1000;
export const MAX_SILENCE_MS = 10000;

/** Parse the configured silence timeout, falling back to 3 s and clamping to 1–10 s. */
export function resolveSilenceMs(raw: string | undefined | null): number {
  const n = Number.parseInt(String(raw ?? "").trim(), 10);
  if (!Number.isFinite(n) || n <= 0) return DEFAULT_SILENCE_MS;
  return Math.min(MAX_SILENCE_MS, Math.max(MIN_SILENCE_MS, n));
}

export function defaultDictationOptions(overrides: Partial<DictationOptions> = {}): DictationOptions {
  return {
    lang: "en-IN",
    silenceMs: DEFAULT_SILENCE_MS,
    trailingWordGraceMs: 1500,
    noSpeechMs: 10000,
    finalizeTimeoutMs: 1500,
    maxRestarts: 3,
    restartWindowMs: 15000,
    ...overrides,
  };
}

const FILLER_ONLY_RE = /^(?:\s*(?:u+m+|u+h+|h+m+|e+r+|a+h+|o+h+|hmm+)[\s,.!?]*)+$/i;

/**
 * Deliberately broad detector for replies that could confirm an order
 * ("yes", "haan", "theek hai", "place it", "हाँ", "कर दो" ...). A false positive
 * only means the user must press Done; a false negative is still caught by the
 * backend confirmation gate, which this does not replace.
 */
const CONFIRMATION_LIKE_RE = new RegExp(
  [
    String.raw`\b(?:yes|yeah|yep|yup|sure|ok|okay|okk|confirm(?:ed)?|proceed|go\s+ahead|do\s+it|place\s+(?:it|the\s+order|my\s+order|order)|order\s+(?:it|now)|correct)\b`,
    String.raw`\b(?:haan|haa|han|haanji|ji|jee|theek|thik|tik|bilkul|chalega|pakka|kar\s*do|kardo|kar\s*dijiye|kar\s*de)\b`,
    "(?:हाँ|हां|जी|ठीक|बिल्कुल|पक्का|कर\\s*दो|कर\\s*दीजिए|चलेगा)",
  ].join("|"),
  "i",
);

/**
 * Any mention of cancelling, anywhere in the transcript ("cancel my order",
 * "yes cancel it", "order cancel kar do", "कैंसिल कर दो"). Cancelling a placed
 * order cannot be undone, so such dictation is held for Done like a confirmation;
 * the backend cancellation-consent gate still decides whether it authorises anything.
 */
const CANCEL_LIKE_RE = /\bcancel\w*|रद्द|कैंसिल|कैंसल/i;

/**
 * True when a transcript could be read as confirming an order, or mentions
 * cancelling one anywhere; otherwise a confirmation word near the start (the
 * backend's own affirmative patterns are anchored at the start of the message),
 * or anywhere in a short reply such as "okay, place it" / "haan kar do".
 */
export function looksLikeConfirmation(text: string): boolean {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return false;
  if (CANCEL_LIKE_RE.test(text)) return true;
  if (CONFIRMATION_LIKE_RE.test(words.slice(0, 3).join(" "))) return true;
  return words.length <= 6 && CONFIRMATION_LIKE_RE.test(words.join(" "));
}

const TRAILING_CONNECTOR_RE =
  /\b(?:and|but|or|with|without|under|for|from|of|to|plus|also|aur|lekin|par|ke|ki|ka|se|mein|wala|wali)\s*[,.]?$/i;

export function endsWithConnector(text: string): boolean {
  return TRAILING_CONNECTOR_RE.test(text.trim());
}

export function isMeaningfulTranscript(text: string): boolean {
  const t = text.trim();
  if (t.length < 2) return false;
  return !FILLER_ONLY_RE.test(t);
}

function joinText(a: string, b: string): string {
  const x = a.trim();
  const y = b.trim();
  if (!x) return y;
  if (!y) return x;
  return `${x} ${y}`;
}

export class VoiceDictationController {
  private readonly create: () => RecognitionLike | null;
  private readonly clock: Scheduler;
  private readonly opts: DictationOptions;
  private readonly cb: DictationCallbacks;

  private phase: DictationPhase = "idle";
  private recognition: RecognitionLike | null = null;
  /** Text carried over from earlier recognition sessions of this dictation. */
  private committed = "";
  /** Final / interim text of the current recognition session. */
  private sessionFinal = "";
  private sessionInterim = "";
  private holdReason: DictationSnapshot["holdReason"] = null;
  private submitted = false;
  private graceUsedFor: string | null = null;
  private restartTimes: number[] = [];
  private silenceTimer: unknown = null;
  private noSpeechTimer: unknown = null;
  private finalizeTimer: unknown = null;

  constructor(
    createRecognition: () => RecognitionLike | null,
    clock: Scheduler,
    options: DictationOptions,
    callbacks: DictationCallbacks,
  ) {
    this.create = createRecognition;
    this.clock = clock;
    this.opts = options;
    this.cb = callbacks;
  }

  get active(): boolean {
    return this.phase !== "idle";
  }

  snapshot(): DictationSnapshot {
    return {
      phase: this.phase,
      finalText: joinText(this.committed, this.sessionFinal),
      interimText: this.sessionInterim.trim(),
      holdReason: this.holdReason,
    };
  }

  /** Full transcript including text still being recognised. */
  transcript(): string {
    return joinText(joinText(this.committed, this.sessionFinal), this.sessionInterim);
  }

  /** Begin a new dictation. Returns false if recognition could not start. */
  start(): boolean {
    if (this.phase !== "idle") return false;
    this.committed = "";
    this.sessionFinal = "";
    this.sessionInterim = "";
    this.holdReason = null;
    this.submitted = false;
    this.graceUsedFor = null;
    this.restartTimes = [];
    if (!this.openSession()) return false;
    this.phase = "listening";
    this.armNoSpeechTimer();
    this.emit();
    return true;
  }

  /** Explicit user action: finish now and send the transcript once. */
  done(): void {
    if (this.phase === "listening") {
      this.finish();
    } else if (this.phase === "held") {
      this.complete();
    }
  }

  /** Explicit user action: discard the dictation without sending anything. */
  cancel(): void {
    if (this.phase === "idle") return;
    this.teardown(true);
    this.cb.onEnd({ reason: "cancelled" });
  }

  /** Stop silently (component unmount). Never sends. */
  dispose(): void {
    if (this.phase === "idle") return;
    this.teardown(true);
  }

  // ---------------------------------------------------------------------------

  private openSession(): boolean {
    let rec: RecognitionLike | null = null;
    try {
      rec = this.create();
    } catch {
      rec = null;
    }
    if (!rec) return false;
    rec.lang = this.opts.lang;
    rec.continuous = true;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    this.sessionFinal = "";
    this.sessionInterim = "";
    // Each handler checks it still belongs to the current session, so late
    // events from an older recognizer can never change state or send.
    rec.onresult = (event) => {
      if (this.recognition !== rec) return;
      this.handleResult(event);
    };
    rec.onerror = (event) => {
      if (this.recognition !== rec) return;
      this.handleError(event.error);
    };
    rec.onend = () => {
      if (this.recognition !== rec) return;
      this.handleEnd();
    };
    this.recognition = rec;
    try {
      rec.start();
    } catch {
      this.recognition = null;
      return false;
    }
    return true;
  }

  private handleResult(event: Parameters<NonNullable<RecognitionLike["onresult"]>>[0]): void {
    if (this.phase !== "listening" && this.phase !== "finishing") return;
    // Rebuild this session's text from the full, cumulative result list so a
    // revised interim never duplicates text.
    let fin = "";
    let interim = "";
    for (let i = 0; i < event.results.length; i += 1) {
      const result = event.results[i];
      const piece = result?.[0]?.transcript ?? "";
      if (result.isFinal) fin = joinText(fin, piece);
      else interim = joinText(interim, piece);
    }
    this.sessionFinal = fin;
    this.sessionInterim = interim;
    if (this.transcript()) this.clearTimer("noSpeechTimer");
    if (this.phase === "listening") this.armSilenceTimer(this.opts.silenceMs);
    this.emit();
  }

  private handleError(code: string): void {
    if (code === "aborted") return; // our own abort()
    if (code === "no-speech") {
      if (!isMeaningfulTranscript(this.transcript())) {
        this.teardown(false);
        this.cb.onEnd({ reason: "no_speech" });
      } else {
        // Speech already captured, then silence: same as the silence timer.
        this.onSilence(true);
      }
      return;
    }
    // Permission, device, network, language or unknown errors: stop without
    // sending; anything already heard is handed back for review, never sent.
    const kept = this.transcript();
    this.teardown(true);
    this.cb.onEnd({ reason: "error", errorCode: code, keptText: isMeaningfulTranscript(kept) ? kept : undefined });
  }

  private handleEnd(): void {
    if (this.phase === "finishing") {
      this.complete();
      return;
    }
    if (this.phase === "held") {
      // We stopped recognition ourselves to wait for Done.
      this.recognition = null;
      return;
    }
    if (this.phase !== "listening") return;

    // The browser ended recognition on its own (pause, time limit, network
    // blip). Keep everything heard so far and listen again.
    this.committed = this.transcript();
    this.sessionFinal = "";
    this.sessionInterim = "";
    const now = this.clock.now();
    this.restartTimes = this.restartTimes.filter((t) => now - t < this.opts.restartWindowMs);
    this.restartTimes.push(now);
    if (this.restartTimes.length > this.opts.maxRestarts) {
      const kept = this.committed;
      this.teardown(false);
      this.cb.onEnd({ reason: "restart_limit", keptText: isMeaningfulTranscript(kept) ? kept : undefined });
      return;
    }
    this.recognition = null;
    if (!this.openSession()) {
      const kept = this.committed;
      this.teardown(false);
      this.cb.onEnd({ reason: "restart_limit", keptText: isMeaningfulTranscript(kept) ? kept : undefined });
      return;
    }
    this.emit();
  }

  private onSilence(fromNoSpeechError = false): void {
    if (this.phase !== "listening") return;
    const text = this.transcript();
    if (!isMeaningfulTranscript(text)) return; // keep waiting; the no-speech timer handles silence-only
    if (!fromNoSpeechError && endsWithConnector(text) && this.graceUsedFor !== text) {
      this.graceUsedFor = text;
      this.armSilenceTimer(this.opts.trailingWordGraceMs);
      return;
    }
    const previewPending = this.cb.isPreviewPending();
    if (previewPending || looksLikeConfirmation(text)) {
      this.hold(previewPending ? "preview_pending" : "confirmation");
      return;
    }
    this.finish();
  }

  /** Stop listening and wait for an explicit Done (or Cancel). Never sends. */
  private hold(reason: NonNullable<DictationSnapshot["holdReason"]>): void {
    this.clearAllTimers();
    this.committed = this.transcript();
    this.sessionFinal = "";
    this.sessionInterim = "";
    this.holdReason = reason;
    this.phase = "held";
    const rec = this.recognition;
    try {
      rec?.stop();
    } catch {
      this.recognition = null;
    }
    this.emit();
  }

  /** Ask the recognizer to flush its last result, then send on `onend`. */
  private finish(): void {
    this.clearAllTimers();
    this.phase = "finishing";
    const rec = this.recognition;
    if (!rec) {
      this.complete();
      return;
    }
    this.finalizeTimer = this.clock.setTimeout(() => this.complete(), this.opts.finalizeTimeoutMs);
    try {
      rec.stop();
    } catch {
      this.complete();
      return;
    }
    this.emit();
  }

  private complete(): void {
    if (this.submitted || this.phase === "idle") return;
    const text = this.transcript().replace(/\s+/g, " ").trim();
    this.teardown(true);
    if (!isMeaningfulTranscript(text)) {
      this.cb.onEnd({ reason: "empty" });
      return;
    }
    this.submitted = true;
    this.cb.onSubmit(text);
    this.cb.onEnd({ reason: "submitted" });
  }

  private teardown(abortRecognition: boolean): void {
    this.clearAllTimers();
    const rec = this.recognition;
    this.recognition = null; // makes every later event from `rec` stale
    if (rec && abortRecognition) {
      try {
        rec.abort();
      } catch {
        // already stopped
      }
    }
    this.phase = "idle";
    this.holdReason = null;
    this.committed = "";
    this.sessionFinal = "";
    this.sessionInterim = "";
    this.emit();
  }

  private armSilenceTimer(ms: number): void {
    this.clearTimer("silenceTimer");
    this.silenceTimer = this.clock.setTimeout(() => {
      this.silenceTimer = null;
      this.onSilence();
    }, ms);
  }

  private armNoSpeechTimer(): void {
    this.clearTimer("noSpeechTimer");
    this.noSpeechTimer = this.clock.setTimeout(() => {
      this.noSpeechTimer = null;
      if (this.phase === "listening" && !isMeaningfulTranscript(this.transcript())) {
        this.teardown(true);
        this.cb.onEnd({ reason: "no_speech" });
      }
    }, this.opts.noSpeechMs);
  }

  private clearTimer(name: "silenceTimer" | "noSpeechTimer" | "finalizeTimer"): void {
    if (this[name] !== null) {
      this.clock.clearTimeout(this[name]);
      this[name] = null;
    }
  }

  private clearAllTimers(): void {
    this.clearTimer("silenceTimer");
    this.clearTimer("noSpeechTimer");
    this.clearTimer("finalizeTimer");
  }

  private emit(): void {
    this.cb.onChange(this.snapshot());
  }
}
