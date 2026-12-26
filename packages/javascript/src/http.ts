import { setTimeout as sleep } from 'node:timers/promises';

import { apiError, ApiError, ConnectionFailed, NevisaError, RateLimited } from './errors.js';
import { VERSION } from './version.js';

const RETRY_READS = new Set([502, 503, 504]);
const LONGEST_WAIT = 65;
/** The connection was never made, so nothing was sent. */
const NOT_SENT = new Set(['ECONNREFUSED', 'ENOTFOUND', 'EAI_AGAIN', 'UND_ERR_CONNECT_TIMEOUT', 'EHOSTUNREACH', 'ENETUNREACH']);

export type RequestInitLike = {
  query?: Record<string, string>;
  json?: unknown;
  form?: FormData;
};

/** Requests with the key, clear errors and safe retries. */
export class Http {
  constructor(
    private readonly apiKey: string,
    readonly baseUrl: string,
    private readonly timeout: number,
    private readonly maxRetries: number,
    private readonly pause: (seconds: number) => Promise<unknown> = (seconds) => sleep(seconds * 1000)
  ) {}

  get headers(): Record<string, string> {
    return { 'X-API-Key': this.apiKey, 'User-Agent': `nevisa-js/${VERSION}` };
  }

  wait(seconds: number) {
    return this.pause(seconds);
  }

  async json<T>(method: string, path: string, init?: RequestInitLike): Promise<T> {
    const response = await this.request(method, path, init);
    const text = await response.text();
    try {
      return JSON.parse(text) as T;
    } catch {
      throw new ApiError('The answer is not JSON. Is the address right?', {
        status: response.status,
        body: text.slice(0, 300),
      });
    }
  }

  async request(method: string, path: string, init: RequestInitLike = {}): Promise<Response> {
    for (let attempt = 0; ; attempt += 1) {
      try {
        return await this.once(method, path, init);
      } catch (error) {
        const seconds = attempt < this.maxRetries ? retryWait(method, error, attempt) : undefined;
        if (seconds === undefined) throw error;
        await this.pause(seconds);
      }
    }
  }

  private async once(method: string, path: string, { query, json, form }: RequestInitLike): Promise<Response> {
    const url = new URL(this.baseUrl + path);
    Object.entries(query ?? {}).forEach(([name, value]) => url.searchParams.set(name, value));
    let response: Response;
    try {
      response = await fetch(url, {
        method,
        headers: { ...this.headers, ...(json === undefined ? {} : { 'Content-Type': 'application/json' }) },
        body: json === undefined ? form : JSON.stringify(json),
        // Redirects are not followed: the key must not go to another address.
        redirect: 'manual',
        signal: AbortSignal.timeout(this.timeout * 1000),
      });
    } catch (error) {
      throw connectionFailed(error);
    }
    if (response.ok) return response;
    if (response.status >= 300 && response.status < 400) {
      await response.body?.cancel();
      throw new ApiError(`The server moved to ${response.headers.get('Location') ?? '?'}. Check baseUrl.`, {
        status: response.status,
      });
    }
    const text = await response.text().catch(() => '');
    let body: unknown;
    try {
      body = JSON.parse(text);
    } catch {
      body = undefined;
    }
    throw apiError(response.status, body, {
      text: response.headers.get('Content-Type')?.startsWith('text/html') ? '' : text,
      retryAfter: response.headers.get('Retry-After'),
    });
  }
}

export function connectionFailed(error: unknown): NevisaError {
  const cause = error instanceof Error && error.cause instanceof Error ? error.cause : error;
  return new ConnectionFailed(cause instanceof Error ? cause.message || cause.name : String(cause), { cause });
}

/**
 * Seconds to wait before another try; undefined to give up.
 *
 * A request over the limit was not processed and one that found no server did not arrive, so both
 * are safe to repeat. Any other failed POST may have been accepted: it is not sent twice, as it
 * could be charged twice.
 */
function retryWait(method: string, error: unknown, attempt: number): number | undefined {
  const backoff = Math.min(8, 0.5 * 2 ** attempt);
  if (error instanceof RateLimited) {
    const seconds = error.retryAfter ?? backoff;
    return seconds <= LONGEST_WAIT ? seconds : undefined;
  }
  if (error instanceof ConnectionFailed) {
    const code = (error.cause as { code?: string } | undefined)?.code ?? '';
    return method === 'GET' || NOT_SENT.has(code) ? backoff : undefined;
  }
  if (method === 'GET' && error instanceof ApiError && RETRY_READS.has(error.status ?? 0)) return backoff;
  return undefined;
}
