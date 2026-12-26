/**
 * Browser voice ordering helpers (bonus: speech input + speech output).
 *
 * Uses the Web Speech API that ships with Chromium-based browsers and Safari:
 * - SpeechRecognition / webkitSpeechRecognition for dictation (en-IN by default,
 *   which also transcribes common Hinglish phrases in Roman script).
 * - speechSynthesis for reading Genie's replies aloud.
 * Everything is feature-detected; unsupported browsers simply hide the controls.
 * Audio never leaves the browser except through the browser's own recognizer.
 */

export interface RecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  maxAlternatives: number;
  onresult: ((event: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }> }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}

type RecognitionCtor = new () => RecognitionLike;

export function getSpeechRecognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as {
    SpeechRecognition?: RecognitionCtor;
    webkitSpeechRecognition?: RecognitionCtor;
  };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

export function isSpeechSynthesisSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window && typeof SpeechSynthesisUtterance !== "undefined";
}

/** Strip markdown-ish symbols and IDs so spoken output sounds natural. */
export function toSpeakableText(text: string): string {
  return text
    .replace(/\*\*|__|`|#+\s/g, "")
    .replace(/\((?:D|R)\d{3,4}\)/g, "")
    .replace(/\b(?:cnf|ORD)[-_][A-Za-z0-9_-]+/g, "")
    .replace(/₹\s?(\d[\d,]*)/g, "$1 rupees")
    .replace(/[•·]/g, ",")
    .replace(/\s{2,}/g, " ")
    .trim()
    .slice(0, 900);
}

export function speak(text: string, lang = "en-IN"): void {
  if (!isSpeechSynthesisSupported()) return;
  const spoken = toSpeakableText(text);
  if (!spoken) return;
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(spoken);
  utterance.lang = lang;
  utterance.rate = 1.02;
  window.speechSynthesis.speak(utterance);
}

export function stopSpeaking(): void {
  if (isSpeechSynthesisSupported()) window.speechSynthesis.cancel();
}

export function describeRecognitionError(code: string): string {
  switch (code) {
    case "not-allowed":
    case "service-not-allowed":
      return "Microphone permission was denied. Allow mic access in your browser to use voice ordering.";
    case "no-speech":
      return "I didn't catch that. Tap the mic and try again.";
    case "audio-capture":
      return "No microphone was found on this device.";
    case "network":
      return "Voice recognition needs a network connection. Please type your order instead.";
    case "language-not-supported":
      return "Voice input isn't available for this language in your browser. Please type your order instead.";
    default:
      return "Voice input stopped unexpectedly. Please try again or type your order.";
  }
}
