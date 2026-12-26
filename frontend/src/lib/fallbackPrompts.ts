/**
 * Starter prompts shown when GET /api/suggestions is unavailable.
 * English is the default language, so these are English only (Hinglish
 * input is still understood if the user types it).
 */
export const FALLBACK_PROMPTS: readonly string[] = [
  "Something spicy under ₹300 that arrives in 30 minutes",
  "Show me top-rated restaurants near me",
  "A light lunch under ₹250",
  "A vegetarian thali under ₹300",
];
