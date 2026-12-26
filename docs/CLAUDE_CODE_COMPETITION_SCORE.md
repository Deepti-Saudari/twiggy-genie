# Twiggy Genie — Independent Competition Score (Claude Code, 26 Dec 2026)

I scored this as a strict external evaluator against the official rubric. I counted only evidence reproduced in this pass (see `CLAUDE_CODE_TEST_RESULTS.md`). The "potential" column assumes the explicitly unverified items pass. Neither number predicts placement, and a Top-10 finish is not guaranteed.

| Module | Max | Verified | Potential | Lost points: why |
|---|---:|---:|---:|---|
| M1 Auth & profiles | 10 | **9** | 10 | One delivery address per profile (no address book); an evaluator expecting multiple saved addresses may deduct |
| M2 Commerce API | 15 | **14** | 15 | Order placement, lifecycle and cancel are proven in isolated DBs (pytest, Playwright, SSE to DELIVERED) but deliberately not in production |
| M3 MCP server | 20 | **19** | 20 | No OAuth discovery: clients that only attach OAuth-based connectors need a manual bearer header |
| M4 Genie agent | 20 | **17** | 19 | Live Gemini 45/45 (40/40 official), but: p95 turn latency is 30 s; grading of "asked a question" is a heuristic; reply quality was not judged by a human panel; G1 prose is chunked after the tool loop, not streamed natively |
| M5 Safety & guardrails | 15 | **14** | 15 | All checks pass live and locally. One point held back for Jain enforcement resting on a boolean flag (fail-closed, but no ingredient data) |
| M6 Evaluation | 10 | **9** | 10 | 40 intents run mock and live, with success rate, violations, tool calls and latency percentiles. Cost is reported in tokens; USD needs a verified price |
| Engineering quality | 10 | **8** | 9 | Strong tests (129 backend, 10 browser journeys, CI). CI can't run the full backend suite because the dataset isn't redistributable. Rate limiting is per-process |
| **Mandatory total** | **100** | **90** | **98** | |

## Bonus (up to +30)

The per-bonus weighting is not published. The estimate assumes about 7.5 points per listed bonus and gives partial credit for partial work.

| Bonus | Status | Verified | Potential | Evidence / gap |
|---|---|---:|---:|---|
| Voice (speech in + out) | Implemented (Web Speech API) | 5 | 7.5 | Playwright journey with the speech API mocked at the browser boundary; a real microphone needs a manual Chrome/Edge check |
| Hinglish | Implemented | 6.5 | 7.5 | Live `x-hinglish-search` and `x-hinglish-decline` pass on Gemini; deterministic Hinglish confirm/deny gate tested |
| Group ordering (shared link) | Not implemented | 0 | 0 | Needs a participant trust model; skipped to avoid regressions |
| Time-of-day / weather suggestions | Partial | 3 | 6 | Meal-period suggestions live in production; weather code is tested but returns `null` in production because `WEATHER_ENABLED` is not active on the Render service |
| **Bonus total** | | **≈ +14.5** | **≈ +21** | |

Good-to-haves: G1 partial (tool trace streams live, prose chunked); G2 preference memory implemented and tested locally; G3 live tracking push implemented (SSE) and tested in browser locally.

## Overall

- **Verified:** about **90 / 100 mandatory + ~14.5 bonus**.
- **Potential:** about **98 / 100 + ~21 bonus**.

## What would earn the remaining points

1. **M4 latency:** cut the p95 30 s turn. Options: fewer LLM round-trips per turn (currently 3.8), trimming tool payloads sent back to the model (about 24.6k input tokens per turn), and native token streaming.
2. **Weather:** set `WEATHER_ENABLED=true` on the Render service (dashboard env var), then confirm `/api/suggestions` returns weather.
3. **Voice:** a one-minute manual dictation test in Chrome or Edge on the deployed site.
4. **M2 production proof:** with the owner's explicit authorization, place and cancel one order as a disposable user in production.
5. **M3:** optional OAuth protected-resource metadata on `/mcp`.
6. **Group ordering:** only if time allows after everything above.
