import type { Page } from "@playwright/test";

/**
 * Scriptable stand-in for the browser Web Speech API, installed before the app loads.
 *
 * It models the Chrome behaviour that matters for dictation:
 * - results are cumulative within one recognition session (`event.results`),
 *   with a trailing interim result that is replaced as speech continues;
 * - with `continuous = false`, the session ends on its own shortly after the
 *   first final result (Chrome's end-of-utterance detection), firing `onend`;
 * - with `continuous = true`, the session keeps listening until stop()/abort()
 *   or until the test simulates an unexpected end.
 *
 * Tests drive speech with `speech(page).interim(...)`, `.final(...)`, etc.
 * This is NOT a real microphone test: it only exercises the app's handling of
 * recognition events.
 */
export async function installFakeSpeech(page: Page, opts: { endpointMs?: number } = {}) {
  await page.addInitScript((endpointMs: number) => {
    type Alt = { transcript: string };
    type Res = Alt[] & { isFinal: boolean };
    const w = window as unknown as Record<string, unknown>;
    const ctl = {
      instances: [] as FakeRecognition[],
      active: null as FakeRecognition | null,
      spoken: [] as string[],
      log: [] as string[],
    };
    w.__speech = ctl;

    function makeResult(text: string, isFinal: boolean): Res {
      return Object.assign([{ transcript: text }], { isFinal });
    }

    class FakeRecognition {
      lang = "";
      interimResults = false;
      continuous = false;
      maxAlternatives = 1;
      onresult: ((e: unknown) => void) | null = null;
      onerror: ((e: unknown) => void) | null = null;
      onend: (() => void) | null = null;
      results: Res[] = [];
      ended = false;
      constructor() {
        ctl.instances.push(this);
      }
      start() {
        ctl.log.push(`start#${ctl.instances.indexOf(this)} continuous=${this.continuous} lang=${this.lang}`);
        ctl.active = this;
        this.results = [];
        this.ended = false;
      }
      fire(index: number) {
        this.onresult?.({ resultIndex: index, results: this.results.slice() });
      }
      pushResult(text: string, isFinal: boolean) {
        const last = this.results[this.results.length - 1];
        if (last && !last.isFinal) this.results.pop();
        this.results.push(makeResult(text, isFinal));
        this.fire(this.results.length - 1);
        if (isFinal && !this.continuous && !this.ended) {
          // Chrome ends a single-utterance session soon after the first final result.
          this.ended = true;
          setTimeout(() => this.finish(), endpointMs);
        }
      }
      finish() {
        ctl.log.push(`end#${ctl.instances.indexOf(this)}`);
        if (ctl.active === this) ctl.active = null;
        this.onend?.();
      }
      stop() {
        ctl.log.push(`stop#${ctl.instances.indexOf(this)}`);
        if (this.ended) return;
        this.ended = true;
        const last = this.results[this.results.length - 1];
        if (last && !last.isFinal) {
          // stop() finalises whatever was being heard.
          this.results[this.results.length - 1] = makeResult(last[0].transcript, true);
          this.fire(this.results.length - 1);
        }
        setTimeout(() => this.finish(), 50);
      }
      abort() {
        ctl.log.push(`abort#${ctl.instances.indexOf(this)}`);
        if (this.ended) return;
        this.ended = true;
        setTimeout(() => {
          this.onerror?.({ error: "aborted" });
          this.finish();
        }, 10);
      }
    }

    w.webkitSpeechRecognition = FakeRecognition;
    w.SpeechRecognition = FakeRecognition;
    const synth = window.speechSynthesis;
    if (synth) {
      synth.speak = (u: SpeechSynthesisUtterance) => {
        ctl.spoken.push(u.text);
      };
    }
  }, opts.endpointMs ?? 800);
}

export function speech(page: Page) {
  const run = (fn: string, arg?: string) =>
    page.evaluate(
      ([f, a]) => {
        const ctl = (window as unknown as { __speech: { active: any } }).__speech;
        const r = ctl.active;
        if (!r) throw new Error(`no active recognition for ${f}`);
        if (f === "interim") r.pushResult(a, false);
        else if (f === "final") r.pushResult(a, true);
        else if (f === "end") {
          r.ended = true;
          r.finish();
        } else if (f === "error") {
          r.ended = true;
          r.onerror?.({ error: a });
          r.finish();
        }
      },
      [fn, arg ?? ""] as const,
    );
  return {
    interim: (text: string) => run("interim", text),
    final: (text: string) => run("final", text),
    endUnexpectedly: () => run("end"),
    error: (code: string) => run("error", code),
    hasActive: () =>
      page.evaluate(() => Boolean((window as unknown as { __speech: { active: unknown } }).__speech.active)),
    instanceCount: () =>
      page.evaluate(() => (window as unknown as { __speech: { instances: unknown[] } }).__speech.instances.length),
    log: () => page.evaluate(() => (window as unknown as { __speech: { log: string[] } }).__speech.log),
    spoken: () => page.evaluate(() => (window as unknown as { __speech: { spoken: string[] } }).__speech.spoken),
  };
}

/** Collect the `message` field of every POST /api/chat the page sends. */
export function captureChatMessages(page: Page): string[] {
  const sent: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "POST" && req.url().includes("/api/chat")) {
      try {
        const body = JSON.parse(req.postData() || "{}") as { message?: string };
        if (typeof body.message === "string") sent.push(body.message);
      } catch {
        // ignore non-JSON bodies
      }
    }
  });
  return sent;
}
