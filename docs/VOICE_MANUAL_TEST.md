# Voice dictation — manual test in Google Chrome

The automated tests (`frontend/src/lib/__tests__/voiceDictation.test.ts` and
`frontend/e2e/voice-dictation.spec.ts`) replace the browser's speech recognizer
with a scripted fake. They prove the app's dictation logic, **not** that real
speech recognition works with a real microphone. Run this checklist in Chrome
before claiming voice works end to end.

## How dictation behaves

| Action | Result |
|---|---|
| 🎤 **Speak your order** | Starts listening. A panel shows a red pulsing dot, the live transcript (words still being recognised appear grey and italic), and **Done** / **Cancel**. |
| Pause while speaking | Keeps listening. Short pauses never send anything. |
| Silence for 3 s after your last words | Sends the whole transcript once. |
| **Done** (or Enter) | Sends immediately, once. |
| **Cancel** (or Esc) | Discards the dictation; nothing is sent; anything you had typed is restored. |
| Reply that sounds like a confirmation ("yes", "haan kar do", "place it"…) | **Never sent by the silence timer.** The panel says so and waits for **Done** or **Cancel**. |
| Any dictation while an order preview card is open | Never sent by the silence timer; waits for **Done**. The preview card's **Confirm & Place Order** / **Reject** buttons work exactly as before. |
| Microphone or network error | Listening stops, an explanation appears, and anything already heard is placed in the message box **unsent**, for you to check and send. |

The silence timeout defaults to 3000 ms. It can be changed at build time with
`NEXT_PUBLIC_VOICE_SILENCE_MS` (clamped to 1000–10000 ms).

## Preparation

1. Use desktop **Google Chrome** (current version) with a working microphone. A headset reduces echo when "Read replies aloud" is on.
2. Use a **test or guest profile only**. Do not confirm real orders against production; for order steps, use a local stack (`scripts/e2e_backend.py` + `npm run dev`) or stop at the preview card and press **Reject**.
3. Open the app and start a guest session (Quick Demo).
4. Open DevTools → Network and filter by `chat` to count `POST /api/chat` requests.

## Steps

Record pass or fail and any notes for each step.

| # | Do this | Expected |
|---|---|---|
| 1 | Click 🎤. When Chrome asks, **Allow** the microphone. | Panel appears: "Listening… I'll send after 3 s of silence, or tap Done." Red dot pulses. |
| 2 | Say "Find me something spicy", **pause about 2 s**, then say "vegetarian under 300". Then stay silent. | Words appear live during speech. Nothing is sent during the pause. About 3 s after you stop, exactly **one** `/api/chat` request is sent with the whole sentence. |
| 3 | Say "I want vegetarian food", **pause about 3 s**, then "but no paneer". | Usually one combined message. If your pause ran longer than the timeout, the first part may be sent on its own. Note how long you actually paused. |
| 4 | Say one complete request and stay silent for 5 s. | Sent once, about 3 s after you stop. Nothing more is sent. |
| 5 | Say a long request with 3–4 natural pauses of 1–2 s. | One message containing every part, in order. |
| 6 | Start dictation, say a few words, press **Done** while still mid-phrase. | Sent immediately, once, including the last words. |
| 7 | Type "draft" in the box, start dictation, speak, press **Cancel**. Repeat and press **Esc** instead. | Nothing sent either time; "draft" is back in the box. |
| 8 | Start dictation and say nothing for about 10 s. | Ends with "I didn't catch that…"; nothing sent. |
| 9 | Start dictation and say "yes". Stay silent 10 s. | **Not sent.** Panel says confirmations are never sent automatically. Press **Cancel**: still nothing sent. |
| 10 | Add a dish and ask for a preview (local stack, or production stopping at the preview). With the preview card open, dictate "add one more" and stay silent. | Not sent automatically; panel says an order preview is open. **Done** sends it. Preview card buttons still work. On production, press **Reject**. Never confirm a real order. |
| 11 | Turn on **Read replies aloud**, dictate a search, wait for the reply. | The reply is spoken. Starting dictation again stops the speech. |
| 12 | Chrome site settings → Microphone → **Block** for this site, reload, click 🎤. | "Microphone permission was denied…" message; panel closes; nothing sent. Re-allow afterwards. |
| 13 | Start dictation, speak a few words, then turn the network off (DevTools → Network → Offline). | A network message appears; what was heard is placed in the message box, **not sent**. Turn the network back on. |
| 14 | Keep dictating continuously for about 70 s (read a long text). | Chrome may restart recognition internally; the transcript keeps growing without losing earlier words; one message at the end. |
| 15 | Open the app in **Firefox**. | No 🎤 button; typing works normally. |
| 16 | Repeat steps 2, 6, 7 and 9 in **Microsoft Edge** (optional). | Same results as Chrome. |
| 17 | **Local stack only** (it needs a placed order). Place an order, then dictate "Actually, I want to change my order" and stay silent. | Sent after about 3 s like any message. Genie checks the order status, explains that a placed order can't be edited, and asks "Would you like me to cancel your current order?". **The order is not cancelled.** |
| 18 | Reply by voice "maybe", then "show me alternatives". | Each is sent after silence; the order stays uncancelled. |
| 19 | Dictate "Yes, cancel it" and stay silent 10 s. | **Not sent**; the panel says it is never sent automatically. Press **Done**: sent once, and the order is cancelled. |
| 20 | Place a fresh order, dictate "I want to change my order", wait for Genie's "Would you like me to cancel your current order?", then dictate only "yes". | "yes" is **held** for Done (not sent by silence). **Done** sends it once; the order is cancelled exactly once. A second **Done** press or tap does not send another message. |
| 21 | Place a fresh order, get the cancellation question again, then dictate "no, keep it". | The order stays uncancelled (check the tracker card). |
| 22 | Dictate "order cancel kar do" and stay silent 10 s; then press **Done**. | Held until **Done**. Genie's reply is in **English**, and the order is cancelled once. |
| 23 | Dictate "cancel my order", then press the panel's **Cancel** button (or Esc). | Nothing is sent and the order is unchanged; the dictation is discarded. |
| 24 | While dictating, press **Done** twice quickly. | Exactly one `/api/chat` request in DevTools. |

Steps 17–23 need a local stack with a real LLM key (`LLM_PROVIDER=gemini`) to judge Genie's wording; with the scripted `scripts/e2e_backend.py` driver only the send/hold behaviour and the order status are meaningful. Whatever Genie says, the order must only change after an explicit cancel request or a "yes" to its own cancellation question: the backend refuses any cancellation without a server-issued consent token.

## Recording results

Note the Chrome version, OS, microphone, and for steps 2–3 how long you actually paused. Report failures with the DevTools console output and the `/api/chat` request payloads.
