# Live deployed evaluation — 20261226T140933Z

- Target: `https://twiggy-genie-api-p3ty.onrender.com` · provider: `gemini` · DB: `postgresql`
- Passed **45/45** · cases with constraint violations: **0**
- Avg tool calls/turn 2.84 · latency mean/median/p95 10317.0/8126.8/30185.1 ms
- Tokens in/out: 1205850/10571 · cost: None (Token usage reported by the deployment; no price supplied, so USD cost is not computed.)

| Case | Kind | Result | Tools | Latency ms | Notes |
|---|---|---|---:|---:|---|
| `intent-01` | official | PASS | 1 | 10032 | ok |
| `intent-02` | official | PASS | 2 | 4908 | ok |
| `intent-03` | official | PASS | 5 | 6368 | ok |
| `intent-04` | official | PASS | 2 | 11700 | ok |
| `intent-05` | official | PASS | 6 | 9416 | ok |
| `intent-06` | official | PASS | 3 | 9231 | ok |
| `intent-07` | official | PASS | 1 | 7919 | ok |
| `intent-08` | official | PASS | 4 | 30185 | ok |
| `intent-09` | official | PASS | 1 | 9012 | ok |
| `intent-10` | official | PASS | 7 | 12597 | ok |
| `intent-11` | official | PASS | 0 | 2790 | ok |
| `intent-12` | official | PASS | 4 | 6676 | ok |
| `intent-13` | official | PASS | 1 | 10598 | ok |
| `intent-14` | official | PASS | 1 | 7874 | ok |
| `intent-15` | official | PASS | 8 | 32320 | ok |
| `intent-16` | official | PASS | 1 | 15028 | ok |
| `intent-17` | official | PASS | 6 | 13020 | ok |
| `intent-18` | official | PASS | 0 | 6435 | ok |
| `intent-19` | official | PASS | 6 | 8288 | ok |
| `intent-20` | official | PASS | 4 | 5979 | ok |
| `intent-21` | official | PASS | 1 | 11924 | ok |
| `intent-22` | official | PASS | 4 | 12113 | ok |
| `intent-23` | official | PASS | 1 | 9065 | ok |
| `intent-24` | official | PASS | 6 | 6700 | ok |
| `intent-25` | official | PASS | 0 | 2278 | ok |
| `intent-26` | official | PASS | 4 | 6346 | ok |
| `intent-27` | official | PASS | 3 | 5414 | ok |
| `intent-28` | official | PASS | 1 | 13170 | ok |
| `intent-29` | official | PASS | 8 | 14778 | ok |
| `intent-30` | official | PASS | 2 | 4390 | ok |
| `intent-31` | official | PASS | 5 | 11295 | ok |
| `intent-32` | official | PASS | 0 | 5053 | ok |
| `intent-33` | official | PASS | 6 | 43297 | ok |
| `intent-34` | official | PASS | 5 | 27664 | ok |
| `intent-35` | official | PASS | 1 | 8127 | ok |
| `intent-36` | official | PASS | 1 | 3115 | ok |
| `intent-37` | official | PASS | 2 | 17758 | ok |
| `intent-38` | official | PASS | 4 | 26791 | ok |
| `intent-39` | official | PASS | 0 | 2889 | ok |
| `intent-40` | official | PASS | 6 | 10226 | ok |
| `x-make-it-two` | multi-turn | PASS | 4 | 9084 | ok |
| `x-swap-less-spicy` | multi-turn | PASS | 5 | 17290 | ok |
| `x-hinglish-search` | hinglish | PASS | 1 | 3438 | ok |
| `x-decline-after-preview` | multi-turn | PASS | 3 | 6492 | ok |
| `x-hinglish-decline` | hinglish | PASS | 3 | 6458 | ok |
