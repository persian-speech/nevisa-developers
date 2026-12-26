import type { Job } from './jobs.js';

/** Every error of this library. */
export class NevisaError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = new.target.name;
  }
}

/** The server was not reached, or the connection broke. */
export class ConnectionFailed extends NevisaError {}

export type ApiErrorDetails = {
  status?: number;
  code?: string;
  body?: unknown;
  retryAfter?: number;
};

/** The server refused a request. `status` is the HTTP status, `code` a short reason. */
export class ApiError extends NevisaError {
  readonly status?: number;
  readonly code: string;
  readonly body: unknown;

  constructor(message: string, details: ApiErrorDetails = {}) {
    super(message);
    this.status = details.status;
    this.code = details.code ?? '';
    this.body = details.body;
  }
}

/** The API key is missing, wrong or revoked. */
export class AuthenticationError extends ApiError {}

/** The account has no tokens left for this request. */
export class NotEnoughCredit extends ApiError {}

/** The service is switched off, or too many of your jobs are waiting (`code`). */
export class PermissionDenied extends ApiError {}

/** There is no such job in this account. */
export class NotFound extends ApiError {}

/** The server cannot answer now (5xx, maintenance). Try again later. */
export class ServiceUnavailable extends ApiError {}

/** Too many requests in a minute. `retryAfter` is the number of seconds to wait. */
export class RateLimited extends ApiError {
  readonly retryAfter?: number;

  constructor(message: string, details: ApiErrorDetails = {}) {
    super(message, details);
    this.retryAfter = details.retryAfter;
  }
}

/** A job ended without a result. `job.status` is failed, canceled or paused. */
export class JobFailed extends NevisaError {
  readonly job: Job;

  constructor(job: Job) {
    super(job.error || `The job is ${job.status}.`);
    this.job = job;
  }
}

/** The job was still running when the waiting time ended. It goes on: `job.wait()` again. */
export class WaitTimeout extends NevisaError {
  readonly job: Job;

  constructor(job: Job) {
    super(`The job ${job.key} is still ${job.status}. It goes on: call wait() again.`);
    this.job = job;
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/** [message, code] of an error answer: ours, the OpenAI shape, or fields with their problems. */
function readError(given: unknown): [string, string] {
  if (!isRecord(given)) return ['', ''];
  const refused = Array.isArray(given.errors) ? given.errors[0] : undefined;
  const body = isRecord(refused) ? refused : given; // one item for a refused file
  const code = String(body.code ?? '');
  const error = body.error || body.detail;
  if (isRecord(error)) return [String(error.message ?? ''), String(error.code ?? code)];
  if (error) return [String(error), code];
  const fields = Object.entries(body)
    .filter(([name]) => name !== 'code')
    .map(([name, problems]) => `${name}: ${[problems].flat().map(String).join(', ')}`);
  return [fields.join('; '), code];
}

const CREDIT_CODES = new Set(['insufficient_credit', 'usage_exceeded', 'usage_exhausted']);

export function apiError(
  status: number | undefined,
  body: unknown,
  { text = '', retryAfter }: { text?: string; retryAfter?: unknown } = {}
): ApiError {
  const [found, code] = readError(body);
  const message = found || text.trim().slice(0, 300) || `HTTP ${status}`;
  const details: ApiErrorDetails = { status, code, body };
  if (status === 429 || code === 'rate_limited' || code === 'rate_limit_exceeded') {
    const seconds = retryAfter === undefined || retryAfter === null ? NaN : Number(retryAfter);
    return new RateLimited(message, {
      ...details,
      retryAfter: Number.isFinite(seconds) ? Math.max(0, seconds) : undefined,
    });
  }
  if (status === 402 || CREDIT_CODES.has(code)) return new NotEnoughCredit(message, details);
  if (status === 401) return new AuthenticationError(message, details);
  if (status === 403) return new PermissionDenied(message, details);
  if (status === 404) return new NotFound(message, details);
  if (status !== undefined && status >= 500) return new ServiceUnavailable(message, details);
  return new ApiError(message, details);
}
