# Live deployed evaluation — 20261226T133342Z

- Target: `https://twiggy-genie-api-p3ty.onrender.com` · provider: `gemini` · DB: `postgresql`
- Passed **3/3** · cases with constraint violations: **0**
- Avg tool calls/turn 6 · latency mean/median/p95 10362.9/9514.9/13703.0 ms
- Tokens in/out: 142567/530 · cost: None (Token usage reported by the deployment; no price supplied, so USD cost is not computed.)

| Case | Kind | Result | Tools | Latency ms | Notes |
|---|---|---|---:|---:|---|
| `intent-29` | official | PASS | 8 | 13703 | ok |
| `intent-33` | official | PASS | 4 | 9515 | ok |
| `intent-40` | official | PASS | 6 | 7871 | ok |
