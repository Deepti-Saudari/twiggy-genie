import assert from "node:assert/strict";
import { test } from "node:test";
import { consumeSSEStream, flushSSEBuffer, parseSSEChunk } from "../sse.ts";
import type { ParsedSSEEvent } from "../types.ts";

test("parseSSEChunk handles split chunks across event boundaries", () => {
  const part1 = 'event: tool_call\nda';
  const part2 = 'ta: {"step":1,"tool_name":"search_restaurants"}\n\n';

  const res1 = parseSSEChunk("", part1);
  assert.equal(res1.events.length, 0);
  assert.equal(res1.remainder, part1);

  const res2 = parseSSEChunk(res1.remainder, part2);
  assert.equal(res2.events.length, 1);
  assert.deepEqual(res2.events[0], {
    event: "tool_call",
    data: { step: 1, tool_name: "search_restaurants" },
  });
  assert.equal(res2.remainder, "");
});

test("parseSSEChunk handles multiple events in one chunk and CRLF line endings", () => {
  const combined =
    'event: conversation\r\ndata: {"conversation_id":"c1","is_new":true}\r\n\r\n' +
    ': keepalive comment\r\n\r\n' +
    'event: token\r\ndata: {"text":"Hello "}\r\n\r\n' +
    'event: token\r\ndata: {"text":"world!"}\r\n\r\n';

  const { events, remainder } = parseSSEChunk("", combined);
  assert.equal(remainder, "");
  assert.equal(events.length, 3);
  assert.equal(events[0].event, "conversation");
  assert.equal(events[1].data.text, "Hello ");
  assert.equal(events[2].data.text, "world!");
});

test("parseSSEChunk surfaces malformed JSON safely as an error event", () => {
  const { events } = parseSSEChunk("", "event: token\ndata: {broken\n\n");
  assert.equal(events.length, 1);
  assert.equal(events[0].event, "error");
  assert.equal(events[0].data.error_code, "SSE_PARSE_ERROR");
});

test("flushSSEBuffer ignores incomplete trailing chunk safely", () => {
  assert.deepEqual(flushSSEBuffer('event: token\ndata: {"text":"incomp'), []);
  assert.equal(
    flushSSEBuffer('event: done\ndata: {"conversation_id":"c1"}').length,
    1,
  );
});

test("consumeSSEStream reads multi-chunk ReadableStream cleanly", async () => {
  const encoder = new TextEncoder();
  const chunks = [
    'event: conversation\ndata: {"conversation_id":"conv-1","is_new":true}\n',
    '\nevent: token\ndata: {"text":"Hi "}\n\nevent: tok',
    'en\ndata: {"text":"there"}\n\nevent: done\ndata: {"conversation_id":"conv-1","assistant_message_id":"m1","tool_call_count":0}\n\n',
  ];

  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });

  const received: ParsedSSEEvent[] = [];
  await consumeSSEStream(stream, (evt) => received.push(evt));

  assert.deepEqual(
    received.map((e) => e.event),
    ["conversation", "token", "token", "done"],
  );
  const fullText = received
    .filter((e) => e.event === "token")
    .map((e) => String(e.data.text))
    .join("");
  assert.equal(fullText, "Hi there");
});
