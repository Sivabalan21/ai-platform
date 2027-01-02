import { expect, test } from "vitest";
import { readEvents, type ServerEvent } from "@/lib/sse";

function inPiecesOf(size: number, text: string): ReadableStream<Uint8Array> {
  const bytes = new TextEncoder().encode(text);
  return new ReadableStream({
    start(controller) {
      for (let i = 0; i < bytes.length; i += size) controller.enqueue(bytes.slice(i, i + size));
      controller.close();
    },
  });
}

async function collect(stream: ReadableStream<Uint8Array>): Promise<ServerEvent[]> {
  const events = [];
  for await (const event of readEvents(stream)) events.push(event);
  return events;
}

const TEXT =
  'event: text\ndata: {"text": "Grüße 👋\\n\\n"}\n\nevent: end\ndata: {"finish_reason": "stop"}\n\n';

// One byte at a time also cuts through the middle of ü and 👋.
test.each([1, 7, 10_000])("events survive pieces of %i bytes", async (size) => {
  expect(await collect(inPiecesOf(size, TEXT))).toEqual([
    { name: "text", data: { text: "Grüße 👋\n\n" } },
    { name: "end", data: { finish_reason: "stop" } },
  ]);
});

test("an event that was cut off is not reported", async () => {
  expect(await collect(inPiecesOf(5, TEXT + 'event: text\ndata: {"te'))).toHaveLength(2);
});

test("stopping early closes the connection", async () => {
  let cancelled = false;
  const stream = new ReadableStream<Uint8Array>({
    pull: (controller) => controller.enqueue(new TextEncoder().encode('data: {"a": 1}\n\n')),
    cancel: () => void (cancelled = true),
  });
  for await (const event of readEvents(stream)) {
    expect(event.name).toBe("message");
    break;
  }
  expect(cancelled).toBe(true);
});
