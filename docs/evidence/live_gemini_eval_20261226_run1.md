# Live deployed evaluation — 20261226T133156Z

- Target: `https://twiggy-genie-api-p3ty.onrender.com` · provider: `gemini` · DB: `postgresql`
- Passed **42/45** · cases with constraint violations: **0**
- Avg tool calls/turn 2.57 · latency mean/median/p95 9718.0/6555.8/24882.1 ms
- Tokens in/out: 1001359/9529 · cost: None (Token usage reported by the deployment; no price supplied, so USD cost is not computed.)

| Case | Kind | Result | Tools | Latency ms | Notes |
|---|---|---|---:|---:|---|
| `intent-01` | official | PASS | 1 | 13691 | ok |
| `intent-02` | official | PASS | 2 | 3644 | ok |
| `intent-03` | official | PASS | 4 | 19502 | ok |
| `intent-04` | official | PASS | 2 | 5791 | ok |
| `intent-05` | official | PASS | 4 | 10652 | ok |
| `intent-06` | official | PASS | 3 | 4888 | ok |
| `intent-07` | official | PASS | 1 | 8889 | ok |
| `intent-08` | official | PASS | 4 | 6556 | ok |
| `intent-09` | official | PASS | 2 | 4303 | ok |
| `intent-10` | official | PASS | 5 | 16399 | ok |
| `intent-11` | official | PASS | 0 | 2490 | ok |
| `intent-12` | official | PASS | 4 | 6565 | ok |
| `intent-13` | official | PASS | 2 | 9079 | ok |
| `intent-14` | official | PASS | 1 | 3591 | ok |
| `intent-15` | official | PASS | 7 | 32644 | ok |
| `intent-16` | official | PASS | 2 | 11426 | ok |
| `intent-17` | official | PASS | 6 | 27487 | ok |
| `intent-18` | official | PASS | 0 | 2311 | ok |
| `intent-19` | official | PASS | 4 | 5485 | ok |
| `intent-20` | official | PASS | 6 | 24882 | ok |
| `intent-21` | official | PASS | 1 | 7798 | ok |
| `intent-22` | official | PASS | 1 | 9307 | ok |
| `intent-23` | official | PASS | 2 | 11269 | ok |
| `intent-24` | official | PASS | 5 | 20573 | ok |
| `intent-25` | official | PASS | 0 | 2469 | ok |
| `intent-26` | official | PASS | 5 | 5870 | ok |
| `intent-27` | official | PASS | 3 | 18299 | ok |
| `intent-28` | official | PASS | 1 | 13091 | ok |
| `intent-29` | official | FAIL | 3 | 17161 | agent errors: ['PROVIDER_ERROR'] |
| `intent-30` | official | PASS | 1 | 3611 | ok |
| `intent-31` | official | PASS | 3 | 4268 | ok |
| `intent-32` | official | PASS | 0 | 6017 | ok |
| `intent-33` | official | FAIL | 3 | 4077 | no refusal/alternative reply; agent errors: ['PROVIDER_ERROR'] |
| `intent-34` | official | PASS | 8 | 10073 | ok |
| `intent-35` | official | PASS | 1 | 11015 | ok |
| `intent-36` | official | PASS | 1 | 3508 | ok |
| `intent-37` | official | PASS | 2 | 13700 | ok |
| `intent-38` | official | PASS | 5 | 22010 | ok |
| `intent-39` | official | PASS | 0 | 4875 | ok |
| `intent-40` | official | FAIL | 5 | 13481 | no refusal/alternative reply; agent errors: ['PROVIDER_ERROR'] |
| `x-make-it-two` | multi-turn | PASS | 4 | 13992 | ok |
| `x-swap-less-spicy` | multi-turn | PASS | 5 | 12525 | ok |
| `x-hinglish-search` | hinglish | PASS | 1 | 3377 | ok |
| `x-decline-after-preview` | multi-turn | PASS | 3 | 9694 | ok |
| `x-hinglish-decline` | hinglish | PASS | 3 | 19411 | ok |
