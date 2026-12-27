import assert from "node:assert/strict";
import { test } from "node:test";
import type { RecognitionLike } from "../voice.ts";
import {
  DEFAULT_SILENCE_MS,
  VoiceDictationController,
  defaultDictationOptions,
  endsWithConnector,
  isMeaningfulTranscript,
  looksLikeConfirmation,
  resolveSilenceMs,
  type DictationEnd,
  type DictationOptions,
  type DictationSnapshot,
  type Scheduler,
} from "../voiceDictation.ts";

// ---------------------------------------------------------------------------
// Test doubles: a manual clock and a recognizer that mimics Chrome's
// cumulative result list (trailing interim replaced as speech continues).
// ---------------------------------------------------------------------------

class FakeClock implements Scheduler {
  private t = 0;
  private seq = 0;
  private timers = new Map<number, { at: number; fn: () => void }>();
  now() {
    return this.t;
  }
  setTimeout(fn: () => void, ms: number) {
    const id = ++this.seq;
    this.timers.set(id, { at: this.t + ms, fn });
    return id;
  }
  clearTimeout(handle: unknown) {
    this.timers.delete(handle as number);
  }
  advance(ms: number) {
    const end = this.t + ms;
    for (;;) {
      let nextId = -1;
      let nextAt = Infinity;
      for (const [id, timer] of this.timers) {
        if (timer.at <= end && timer.at < nextAt) {
          nextAt = timer.at;
          nextId = id;
        }
      }
      if (nextId < 0) break;
      const timer = this.timers.get(nextId)!;
      this.timers.delete(nextId);
      this.t = timer.at;
      timer.fn();
    }
    this.t = end;
  }
}

type Res = { transcript: string }[] & { isFinal: boolean };

class FakeRecognition implements RecognitionLike {
  lang = "";
  interimResults = false;
  continuous = false;
  maxAlternatives = 1;
  onresult: RecognitionLike["onresult"] = null;
  onerror: RecognitionLike["onerror"] = null;
  onend: RecognitionLike["onend"] = null;
  results: Res[] = [];
  started = 0;
  stopped = 0;
  aborted = 0;
  private readonly clock: FakeClock;
  private readonly autoEndOnStop: boolean;
  constructor(clock: FakeClock, autoEndOnStop = true) {
    this.clock = clock;
    this.autoEndOnStop = autoEndOnStop;
  }
  start() {
    this.started += 1;
  }
  stop() {
    this.stopped += 1;
    const last = this.results[this.results.length - 1];
    if (last && !last.isFinal) {
      this.results[this.results.length - 1] = Object.assign([{ transcript: last[0].transcript }], { isFinal: true });
      this.fire(this.results.length - 1);
    }
    if (this.autoEndOnStop) this.clock.setTimeout(() => this.onend?.(), 100);
  }
  abort() {
    this.aborted += 1;
    this.clock.setTimeout(() => {
      this.onerror?.({ error: "aborted" });
      this.onend?.();
    }, 10);
  }
  fire(index: number) {
    this.onresult?.({ resultIndex: index, results: this.results.slice() });
  }
  say(text: string, isFinal = true) {
    const last = this.results[this.results.length - 1];
    if (last && !last.isFinal) this.results.pop();
    this.results.push(Object.assign([{ transcript: text }], { isFinal }));
    this.fire(this.results.length - 1);
  }
}

function setup(opts: Partial<DictationOptions> = {}, extra: { previewPending?: boolean; autoEndOnStop?: boolean } = {}) {
  const clock = new FakeClock();
  const recognitions: FakeRecognition[] = [];
  const sent: string[] = [];
  const ends: DictationEnd[] = [];
  const snapshots: DictationSnapshot[] = [];
  let previewPending = extra.previewPending ?? false;
  const ctl = new VoiceDictationController(
    () => {
      const r = new FakeRecognition(clock, extra.autoEndOnStop ?? true);
      recognitions.push(r);
      return r;
    },
    clock,
    defaultDictationOptions(opts),
    {
      onChange: (s) => snapshots.push(s),
      onSubmit: (t) => sent.push(t),
      onEnd: (e) => ends.push(e),
      isPreviewPending: () => previewPending,
    },
  );
  return {
    clock,
    ctl,
    sent,
    ends,
    snapshots,
    rec: () => recognitions[recognitions.length - 1],
    recognitions,
    setPreviewPending: (v: boolean) => {
      previewPending = v;
    },
  };
}

// ---------------------------------------------------------------------------
// Configuration and helpers
// ---------------------------------------------------------------------------

test("silence timeout defaults to 3 s and clamps configured values to 1–10 s", () => {
  assert.equal(DEFAULT_SILENCE_MS, 3000);
  assert.equal(resolveSilenceMs(undefined), 3000);
  assert.equal(resolveSilenceMs(""), 3000);
  assert.equal(resolveSilenceMs("abc"), 3000);
  assert.equal(resolveSilenceMs("-5"), 3000);
  assert.equal(resolveSilenceMs("2500"), 2500);
  assert.equal(resolveSilenceMs("200"), 1000);
  assert.equal(resolveSilenceMs("60000"), 10000);
});

test("recognition is started in continuous mode with interim results", () => {
  const h = setup({ lang: "en-IN" });
  assert.equal(h.ctl.start(), true);
  const r = h.rec();
  assert.equal(r.continuous, true);
  assert.equal(r.interimResults, true);
  assert.equal(r.lang, "en-IN");
  assert.equal(r.started, 1);
});

test("confirmation-like replies are detected; ordinary requests are not", () => {
  for (const t of ["yes", "Yes please", "okay place it", "haan kar do", "theek hai", "sure go ahead", "हाँ कर दो", "confirm"]) {
    assert.equal(looksLikeConfirmation(t), true, t);
  }
  for (const t of [
    "Find me something spicy vegetarian under 300",
    "I want vegetarian food but no paneer",
    "pizza ya burger under 400",
    "show me the menu for R001",
    "",
  ]) {
    assert.equal(looksLikeConfirmation(t), false, t);
  }
});

test("filler-only and empty transcripts are not meaningful; trailing connectors are detected", () => {
  assert.equal(isMeaningfulTranscript(""), false);
  assert.equal(isMeaningfulTranscript("  um "), false);
  assert.equal(isMeaningfulTranscript("uh, hmm"), false);
  assert.equal(isMeaningfulTranscript("dosa"), true);
  assert.equal(endsWithConnector("biryani and"), true);
  assert.equal(endsWithConnector("kuch spicy 300 ke"), true);
  assert.equal(endsWithConnector("biryani under 300"), false);
});

// ---------------------------------------------------------------------------
// Scenarios A–H
// ---------------------------------------------------------------------------

test("A: a 2-second pause does not send; the full request is sent once after 3 s of silence", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Find me", false);
  h.rec().say("Find me something spicy");
  h.clock.advance(2000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ctl.snapshot().phase, "listening");
  h.rec().say("vegetarian", false);
  h.rec().say("vegetarian under 300");
  h.clock.advance(2999);
  assert.deepEqual(h.sent, []);
  h.clock.advance(1 + 100); // silence timer, then recognizer onend
  assert.deepEqual(h.sent, ["Find me something spicy vegetarian under 300"]);
  assert.equal(h.ends.at(-1)?.reason, "submitted");
});

test("B: a pause just under the timeout keeps listening; text after it is included", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("I want vegetarian food");
  h.clock.advance(2900); // ~3 s spoken pause; the last result arrives a little after the words
  assert.deepEqual(h.sent, []);
  h.rec().say("but no paneer");
  h.clock.advance(3100);
  assert.deepEqual(h.sent, ["I want vegetarian food but no paneer"]);
});

test("B': with a shorter configured timeout, a longer pause completes the dictation (configurable)", () => {
  const h = setup({ silenceMs: 2000 });
  h.ctl.start();
  h.rec().say("I want vegetarian food");
  h.clock.advance(2000 + 100);
  assert.deepEqual(h.sent, ["I want vegetarian food"]);
});

test("C: a complete request followed by silence is sent exactly once", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Show me biryani under 300 in Hyderabad");
  h.clock.advance(3100);
  h.clock.advance(10000);
  assert.deepEqual(h.sent, ["Show me biryani under 300 in Hyderabad"]);
  assert.equal(h.ctl.active, false);
});

test("D: several natural pauses produce one transcript, in order", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("I'd like a veg thali");
  h.clock.advance(1500);
  h.rec().say("and a sweet lassi");
  h.clock.advance(2500);
  h.rec().say("from somewhere open now");
  h.clock.advance(1000);
  h.rec().say("under 400 rupees");
  h.clock.advance(3100);
  assert.deepEqual(h.sent, ["I'd like a veg thali and a sweet lassi from somewhere open now under 400 rupees"]);
});

test("E: Done sends immediately, includes the text still being recognised, and only once", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Two masala dosas");
  h.rec().say("from R001", false);
  h.ctl.done();
  h.ctl.done(); // double press
  h.clock.advance(200);
  h.clock.advance(5000);
  assert.deepEqual(h.sent, ["Two masala dosas from R001"]);
});

test("E': Done still sends if the recognizer never fires onend", () => {
  const h = setup({}, { autoEndOnStop: false });
  h.ctl.start();
  h.rec().say("Paneer-free thali");
  h.ctl.done();
  assert.deepEqual(h.sent, []);
  h.clock.advance(1500);
  assert.deepEqual(h.sent, ["Paneer-free thali"]);
});

test("F: Cancel discards the dictation and nothing is ever sent", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Order something");
  h.ctl.cancel();
  h.clock.advance(20000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ends.at(-1)?.reason, "cancelled");
  assert.equal(h.rec().aborted, 1);
  assert.equal(h.ctl.active, false);
});

test("G: an unexpected recognition end restarts listening and keeps the transcript", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Something spicy");
  h.rec().say("and veg", false);
  h.rec().onend?.(); // browser ends the session on its own
  assert.equal(h.recognitions.length, 2);
  assert.equal(h.rec().started, 1);
  assert.equal(h.ctl.snapshot().finalText, "Something spicy and veg");
  h.rec().say("under 300");
  h.clock.advance(3100);
  assert.deepEqual(h.sent, ["Something spicy and veg under 300"]);
});

test("G': repeated unexpected ends stop listening and keep the text unsent", () => {
  const h = setup({ maxRestarts: 3 });
  h.ctl.start();
  h.rec().say("Biryani for two");
  for (let i = 0; i < 4; i += 1) h.rec().onend?.();
  assert.deepEqual(h.sent, []);
  assert.equal(h.ends.at(-1)?.reason, "restart_limit");
  assert.equal(h.ends.at(-1)?.keptText, "Biryani for two");
  assert.equal(h.ctl.active, false);
});

test("H: many interim results are shown live and never duplicate text", () => {
  const h = setup();
  h.ctl.start();
  for (const partial of ["Find", "Find me", "Find me some", "Find me some spicy", "Find me something spicy"]) {
    h.rec().say(partial, false);
  }
  assert.equal(h.ctl.snapshot().interimText, "Find me something spicy");
  assert.equal(h.ctl.snapshot().finalText, "");
  h.rec().say("Find me something spicy");
  assert.equal(h.ctl.snapshot().finalText, "Find me something spicy");
  assert.equal(h.ctl.snapshot().interimText, "");
  h.clock.advance(3100);
  assert.deepEqual(h.sent, ["Find me something spicy"]);
});

// ---------------------------------------------------------------------------
// Order-confirmation safety
// ---------------------------------------------------------------------------

test("an affirmative reply is never sent by the silence timer; it waits for Done", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Yes place the order");
  h.clock.advance(60000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ctl.snapshot().phase, "held");
  assert.equal(h.ctl.snapshot().holdReason, "confirmation");
  h.ctl.done();
  assert.deepEqual(h.sent, ["Yes place the order"]);
});

test("spoken cancellation consent is held for Done wherever 'cancel' appears", () => {
  for (const t of [
    "Yes cancel it",
    "cancel my order",
    "could you please go ahead and cancel my current order for me",
    "order cancel kar do",
    "ऑर्डर कैंसिल कर दो",
  ]) {
    assert.equal(looksLikeConfirmation(t), true, t);
  }
});

test("'actually I want to change my order' is an ordinary message: sent after 3 s of silence, not held", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("actually I want to change my order");
  h.clock.advance(2900);
  assert.deepEqual(h.sent, []); // still listening before the 3 s timeout
  assert.equal(h.ctl.snapshot().holdReason, null);
  h.clock.advance(200);
  h.clock.advance(2000); // recognizer stops and finalises
  assert.deepEqual(h.sent, ["actually I want to change my order"]);
});

test("'yes cancel it' is never sent by the silence timer; only Done sends it, once", () => {
  for (const phrase of ["yes cancel it", "cancel my order", "order cancel kar do"]) {
    const h = setup();
    h.ctl.start();
    h.rec().say(phrase);
    h.clock.advance(60000);
    assert.deepEqual(h.sent, [], phrase);
    assert.equal(h.ctl.snapshot().holdReason, "confirmation", phrase);
    h.ctl.done();
    h.ctl.done();
    assert.deepEqual(h.sent, [phrase], phrase);
  }
});

test("Cancel on a held 'cancel my order' dictation sends nothing", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("cancel my order");
  h.clock.advance(10000);
  h.ctl.cancel();
  h.clock.advance(60000);
  assert.deepEqual(h.sent, []);
});

test("while an order preview is pending, no transcript is sent by silence", () => {
  const h = setup({}, { previewPending: true });
  h.ctl.start();
  h.rec().say("add one more dosa");
  h.clock.advance(60000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ctl.snapshot().holdReason, "preview_pending");
  h.ctl.cancel();
  assert.deepEqual(h.sent, []);
});

test("'yes… (pause) …wait, change it' is held, not sent as a bare 'yes'", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Yes");
  h.clock.advance(2500);
  h.rec().say("wait change it");
  h.clock.advance(60000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ctl.snapshot().phase, "held");
});

test("a no-speech error after an affirmative reply still waits for Done", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("haan kar do");
  h.rec().onerror?.({ error: "no-speech" });
  h.clock.advance(60000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ctl.snapshot().phase, "held");
});

// ---------------------------------------------------------------------------
// Errors, empty input, stale events
// ---------------------------------------------------------------------------

test("silence with no speech at all ends without sending", () => {
  const h = setup({ noSpeechMs: 8000 });
  h.ctl.start();
  h.clock.advance(8000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ends.at(-1)?.reason, "no_speech");
});

test("filler-only speech is never sent", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("um");
  h.ctl.done();
  h.clock.advance(5000);
  assert.deepEqual(h.sent, []);
  assert.equal(h.ends.at(-1)?.reason, "empty");
});

test("a trailing connecting word gets one extra grace period", () => {
  const h = setup({ trailingWordGraceMs: 1500 });
  h.ctl.start();
  h.rec().say("Paneer tikka and");
  h.clock.advance(3000 + 1000);
  assert.deepEqual(h.sent, []);
  h.rec().say("garlic naan");
  h.clock.advance(3100);
  assert.deepEqual(h.sent, ["Paneer tikka and garlic naan"]);
});

for (const code of ["not-allowed", "service-not-allowed", "audio-capture", "network", "language-not-supported"]) {
  test(`error '${code}' stops listening, sends nothing, and hands back what was heard`, () => {
    const h = setup();
    h.ctl.start();
    h.rec().say("Spicy paneer under 300");
    h.rec().onerror?.({ error: code });
    h.rec().onend?.();
    h.clock.advance(60000);
    assert.deepEqual(h.sent, []);
    assert.equal(h.ends.at(-1)?.reason, "error");
    assert.equal(h.ends.at(-1)?.errorCode, code);
    assert.equal(h.ends.at(-1)?.keptText, "Spicy paneer under 300");
    assert.equal(h.ctl.active, false);
  });
}

test("permission denied before any speech reports the error with nothing kept", () => {
  const h = setup();
  h.ctl.start();
  h.rec().onerror?.({ error: "not-allowed" });
  assert.equal(h.ends.at(-1)?.errorCode, "not-allowed");
  assert.equal(h.ends.at(-1)?.keptText, undefined);
});

test("events from an earlier recognizer are ignored after a restart or after sending", () => {
  const h = setup();
  h.ctl.start();
  const first = h.rec();
  first.say("Masala dosa");
  first.onend?.(); // restart -> second recognizer
  first.say("STALE TEXT"); // late result from the old session
  first.onend?.();
  assert.equal(h.recognitions.length, 2);
  assert.equal(h.ctl.snapshot().finalText, "Masala dosa");
  h.clock.advance(3100);
  assert.deepEqual(h.sent, ["Masala dosa"]);
  // Late events after sending are ignored too.
  const second = h.recognitions[1];
  second.say("another order");
  second.onend?.();
  h.clock.advance(10000);
  assert.deepEqual(h.sent, ["Masala dosa"]);
});

test("start() while a dictation is active is ignored (no double session)", () => {
  const h = setup();
  assert.equal(h.ctl.start(), true);
  assert.equal(h.ctl.start(), false);
  assert.equal(h.recognitions.length, 1);
});

test("unsupported browser: start() returns false when no recognizer can be created", () => {
  const clock = new FakeClock();
  const ctl = new VoiceDictationController(() => null, clock, defaultDictationOptions(), {
    onChange: () => {},
    onSubmit: () => assert.fail("must not send"),
    onEnd: () => {},
    isPreviewPending: () => false,
  });
  assert.equal(ctl.start(), false);
  assert.equal(ctl.active, false);
});

test("dispose() during dictation never sends", () => {
  const h = setup();
  h.ctl.start();
  h.rec().say("Veg biryani");
  h.ctl.dispose();
  h.clock.advance(60000);
  assert.deepEqual(h.sent, []);
});
