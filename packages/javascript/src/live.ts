import { apiError, ConnectionFailed } from './errors.js';

/** How far the sound may run ahead of real time: the server reads it as it is spoken. */
const LEAD_SECONDS = 2;
const PIECE_BYTES = 32_000;

export type LiveEvent = {
  /**
   * `partial`: the text of the phrase so far; it replaces the last partial with the same
   * `utterance`. `final`: the phrase is finished and this text stays.
   */
  type: 'partial' | 'final';
  text: string;
  utterance: number;
  /** Seconds from the start, for a `final`. */
  start: number | null;
  end: number | null;
};

type Message = {
  type: string;
  text?: string;
  utterance?: number;
  segment?: { start_time?: number; end_time?: number };
  detail?: string;
  error?: string;
  code?: string;
  retry_after?: number;
};

export type Sound = AsyncIterable<Uint8Array> | Iterable<Uint8Array>;

const REFUSED: Record<number, string> = {
  4401: 'The API key is not valid.',
  4403: 'The live service is switched off.',
  4429: 'Too many live sessions in a minute.',
};

export async function* liveStream(
  url: string,
  headers: Record<string, string>,
  start: { sample_rate: number; [field: string]: unknown },
  sound: Sound
): AsyncGenerator<LiveEvent, void, void> {
  // The WebSocket of Node (undici) takes headers, which the standard one in a browser does not.
  const socket = new WebSocket(url, { headers } as unknown as string[]);
  socket.binaryType = 'arraybuffer';

  // What came in and was not read yet. An Error ends the stream, null is its good end.
  const inbox: (Message | Error | null)[] = [];
  let wake = () => {};
  const put = (item: Message | Error | null) => {
    inbox.push(item);
    wake();
  };
  let open = true;
  let trouble: unknown;
  let opened = false;
  const quiet = setTimeout(() => put(new ConnectionFailed('The live service does not answer.')), 60_000);

  const send = async () => {
    const began = performance.now();
    let sent = 0;
    try {
      for await (const chunk of sound) {
        for (let offset = 0; offset < chunk.byteLength; offset += PIECE_BYTES) {
          if (!open) return;
          const piece = chunk.slice(offset, offset + PIECE_BYTES);
          socket.send(piece);
          sent += piece.byteLength / 2 / start.sample_rate;
          const ahead = sent - (performance.now() - began) / 1000 - LEAD_SECONDS;
          if (ahead > 0) await new Promise((resolve) => setTimeout(resolve, ahead * 1000));
        }
        if (!open) return;
      }
      if (open) socket.send(JSON.stringify({ type: 'stop' }));
    } catch (error) {
      trouble = error;
      put(null);
    }
  };

  socket.addEventListener('open', () => {
    opened = true;
    socket.send(JSON.stringify(start));
  });
  socket.addEventListener('message', ({ data }) => put(JSON.parse(String(data)) as Message));
  socket.addEventListener('close', ({ code }) => {
    open = false;
    const text = REFUSED[code];
    if (text) put(apiError(code - 4000, undefined, { text }));
    else put(new ConnectionFailed('The live connection was closed.'));
  });
  // A connection that never opened gives no close event in every version of Node.
  socket.addEventListener('error', () => {
    if (!opened) put(new ConnectionFailed('The live service was not reached.'));
  });

  try {
    let sending = false;
    while (true) {
      while (!inbox.length) {
        await new Promise<void>((resolve) => {
          wake = resolve;
        });
      }
      const item = inbox.shift();
      if (trouble !== undefined) throw trouble;
      if (item instanceof Error) throw item;
      if (!item || item.type === 'done') return;
      const { type, detail, code } = item;
      if (type === 'started' && !sending) {
        sending = true;
        clearTimeout(quiet);
        void send();
      } else if (type === 'partial' || type === 'final') {
        yield {
          type,
          text: item.text ?? '',
          utterance: item.utterance ?? 0,
          start: item.segment?.start_time ?? null,
          end: item.segment?.end_time ?? null,
        };
      } else if (type === 'usage_exhausted') {
        throw apiError(402, { error: detail, code: type });
      } else if (type === 'site_unavailable') {
        throw apiError(503, { error: item.error ?? detail, code: code ?? type });
      } else if (type === 'error') {
        throw apiError(code === 'rate_limited' ? 429 : undefined, { error: detail, code }, { retryAfter: item.retry_after });
      }
    }
  } finally {
    open = false;
    clearTimeout(quiet);
    socket.close();
  }
}
