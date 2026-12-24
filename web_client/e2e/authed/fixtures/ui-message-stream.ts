import type { Page, Route } from '@playwright/test';

/**
 * AI SDK UI Message Stream fixture.
 *
 * Mirrors `to_ui_message_stream()` in
 * `backend_python/src/utils/stream_protocol.py` frame-for-frame. Getting this
 * wrong fails silently: `parseJsonEventStream` drops unparseable lines, so the
 * assistant bubble simply never appears (exactly the class of bug that the v5
 * -> v6 protocol migration caused in production).
 */

/** Matches TEXT_PART_ID in stream_protocol.py. */
const TEXT_PART_ID = '0';

const sse = (chunk: Record<string, unknown>) => `data: ${JSON.stringify(chunk)}\n\n`;

export interface UiMessageStreamOptions {
  text: string;
  /** Emits a transient `data-status` frame (drives the thinking indicator). */
  status?: string;
  /** Emits a transient `data-notice` frame (e.g. an attached video that was ignored). */
  notice?: { code: string; message: string };
  /** How finely to split `text` into text-delta frames. */
  chunkSize?: number;
}

export function uiMessageStream({
  text,
  status,
  notice,
  chunkSize = 12,
}: UiMessageStreamOptions): string {
  let out = sse({ type: 'start' });

  if (status) {
    // `transient: true` means the frame reaches onData but is NOT appended to
    // message.parts — that is how a status line shows without polluting the bubble.
    out += sse({ type: 'data-status', data: { type: 'status', message: status }, transient: true });
  }
  if (notice) {
    // Same shape as stream_notice() in stream_protocol.py.
    out += sse({ type: 'data-notice', data: { type: 'notice', level: 'warning', ...notice }, transient: true });
  }

  // text-start is mandatory: without it the v7 reducer throws
  // "Received text-delta for missing text part".
  out += sse({ type: 'text-start', id: TEXT_PART_ID });
  for (let i = 0; i < text.length; i += chunkSize) {
    out += sse({ type: 'text-delta', id: TEXT_PART_ID, delta: text.slice(i, i + chunkSize) });
  }
  out += sse({ type: 'text-end', id: TEXT_PART_ID });
  out += sse({ type: 'finish' });
  out += 'data: [DONE]\n\n';

  return out;
}

export const UI_MESSAGE_STREAM_HEADERS = {
  'Content-Type': 'text/event-stream; charset=utf-8',
  'x-vercel-ai-ui-message-stream': 'v1',
  'Cache-Control': 'no-cache, no-transform, no-store',
  'X-Accel-Buffering': 'no',
};

/**
 * Answers the next `/api/chat` calls of the page with `text`, then a silence of
 * `silenceMs` with the backend's waiting status in it, then `rest`.
 *
 * `route.fulfill` sends the whole body at once, so the pause needs a body that
 * streams: the page's own `fetch` is replaced (call it after the page loaded).
 */
export async function pauseChatHalfway(
  page: Page,
  reply: { text: string; status: string; rest: string; silenceMs: number },
): Promise<void> {
  const frames = {
    before:
      sse({ type: 'start' }) +
      sse({ type: 'text-start', id: TEXT_PART_ID }) +
      sse({ type: 'text-delta', id: TEXT_PART_ID, delta: reply.text }),
    waiting: sse({ type: 'data-status', data: { type: 'status', message: reply.status }, transient: true }),
    after:
      sse({ type: 'text-delta', id: TEXT_PART_ID, delta: reply.rest }) +
      sse({ type: 'text-end', id: TEXT_PART_ID }) +
      sse({ type: 'finish' }) +
      'data: [DONE]\n\n',
  };
  await page.evaluate(
    ({ frames, headers, silenceMs }) => {
      const realFetch = window.fetch.bind(window);
      const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
      window.fetch = async (input, init) => {
        const url = input instanceof Request ? input.url : String(input);
        if (!new URL(url, location.href).pathname.endsWith('/api/chat')) return realFetch(input, init);
        const encoder = new TextEncoder();
        const body = new ReadableStream<Uint8Array>({
          async start(controller) {
            controller.enqueue(encoder.encode(frames.before));
            await pause(silenceMs / 2);
            controller.enqueue(encoder.encode(frames.waiting));
            await pause(silenceMs / 2);
            controller.enqueue(encoder.encode(frames.after));
            controller.close();
          },
        });
        return new Response(body, { status: 200, headers });
      };
    },
    { frames, headers: UI_MESSAGE_STREAM_HEADERS, silenceMs: reply.silenceMs },
  );
}

/**
 * Route handler that answers `/api/chat` with a streamed assistant reply.
 *
 * `delayMs` exists because Playwright fulfils the whole body at once, so the
 * `streaming` status can last a single frame — assert on the thinking
 * indicator only with a delay set.
 */
export function chatStreamHandler(
  text: string,
  opts: { status?: string; notice?: UiMessageStreamOptions['notice']; delayMs?: number } = {},
) {
  return async (route: Route): Promise<void> => {
    if (opts.delayMs) {
      await new Promise((resolve) => setTimeout(resolve, opts.delayMs));
    }
    await route.fulfill({
      status: 200,
      headers: UI_MESSAGE_STREAM_HEADERS,
      body: uiMessageStream({ text, status: opts.status, notice: opts.notice }),
    });
  };
}
