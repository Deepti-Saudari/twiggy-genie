import assert from "node:assert/strict";
import { test } from "node:test";
import { FALLBACK_PROMPTS } from "../fallbackPrompts.ts";

// Distinctive Roman-Hindi words that should not appear in English-default suggestions.
const HINGLISH_MARKERS = ["kuch", "chahiye", "ke andar", "kya", "hai", "karo", "aap", "mein", "nahi"];

test("fallback starter prompts are English only (English is the default language)", () => {
  assert.ok(FALLBACK_PROMPTS.length >= 3);
  for (const prompt of FALLBACK_PROMPTS) {
    assert.doesNotMatch(prompt, /[\u0900-\u097F]/, `Devanagari in: ${prompt}`);
    const words = ` ${prompt.toLowerCase().replace(/[^a-z\s]/g, " ")} `;
    for (const marker of HINGLISH_MARKERS) {
      assert.ok(!words.includes(` ${marker} `), `Hinglish "${marker}" in: ${prompt}`);
    }
  }
});
