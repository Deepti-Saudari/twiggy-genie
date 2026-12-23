// Robust Server-Sent Events (SSE) parser for fetch() + ReadableStream.
// Handles split network chunks, multiple events in one chunk, CRLF/LF newlines,
// multi-line data fields, comment lines, and incomplete trailing buffers safely.

import type { ParsedSSEEvent } from "./types.ts";

export interface SSEParseResult {
  events: ParsedSSEEvent[];
  remainder: string;
}

function parseBlock(rawBlock: string): ParsedSSEEvent | null {
  const lines = rawBlock.split("\n");
  let eventName = "message";
  const dataLines: string[] = [];

  for (const rawLine of lines) {
    const line = rawLine.trimEnd();
    if (!line || line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      eventName = line.slice("event:".length).trim() || "message";
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice("data:".length).trimStart());
    }
  }

  if (dataLines.length === 0) {
    return null;
  }

  const rawData = dataLines.join("\n").trim();
  if (!rawData) {
    return null;
  }

  try {
    const parsed = JSON.parse(rawData);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
      return { event: eventName, data: parsed as Record<string, unknown> };
    }
    return { event: eventName, data: { value: parsed } };
  } catch {
    return {
      event: "error",
      data: {
        error_code: "SSE_PARSE_ERROR",
        message: "Received an unreadable event chunk from the server.",
      },
    };
  }
}

export function parseSSEChunk(buffer: string, chunk: string): SSEParseResult {
  const normalized = (buffer + chunk).replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const blocks = normalized.split("\n\n");
  const remainder = blocks.pop() ?? "";
  const events: ParsedSSEEvent[] = [];

  for (const block of blocks) {
    const event = parseBlock(block);
    if (event) {
      events.push(event);
    }
  }

  return { events, remainder };
}

export function flushSSEBuffer(remainder: string): ParsedSSEEvent[] {
  const trimmed = remainder.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
  if (!trimmed) {
    return [];
  }
  // Only attempt to parse if a complete `data:` line containing valid JSON is present.
  const hasCompleteData = trimmed.split("\n").some((line) => line.startsWith("data:"));
  if (!hasCompleteData) {
    return [];
  }
  const event = parseBlock(trimmed);
  if (!event || event.data.error_code === "SSE_PARSE_ERROR") {
    // Discard genuinely truncated trailing chunk cleanly instead of surfacing a fake error.
    return [];
  }
  return [event];
}

export async function consumeSSEStream(
  stream: ReadableStream<Uint8Array>,
  onEvent: (event: ParsedSSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder("utf-8");
  let remainder = "";

  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel();
        break;
      }
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      const decoded = decoder.decode(value, { stream: true });
      const { events, remainder: nextRemainder } = parseSSEChunk(remainder, decoded);
      remainder = nextRemainder;
      for (const evt of events) {
        onEvent(evt);
      }
    }

    const tail = decoder.decode();
    if (tail) {
      const { events, remainder: nextRemainder } = parseSSEChunk(remainder, tail);
      remainder = nextRemainder;
      for (const evt of events) {
        onEvent(evt);
      }
    }

    for (const evt of flushSSEBuffer(remainder)) {
      onEvent(evt);
    }
  } finally {
    reader.releaseLock();
  }
}
