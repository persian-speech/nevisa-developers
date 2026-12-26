import { openAsBlob } from 'node:fs';
import { stat } from 'node:fs/promises';
import { basename } from 'node:path';

import { apiError, ApiError, AuthenticationError, NevisaError } from './errors.js';
import { connectionFailed, Http } from './http.js';
import { Document, Speech, Transcript, Translation } from './jobs.js';
import type { Job, JobData } from './jobs.js';
import { liveStream } from './live.js';
import type { LiveEvent, Sound } from './live.js';

export * from './errors.js';
export { Document, Job, Speech, Transcript, Translation } from './jobs.js';
export type {
  DocumentFormat,
  JobData,
  JobStatus,
  Page,
  Segment,
  SpeechFormat,
  TranscriptFormat,
  TranslationFormat,
  WaitOptions,
  Word,
} from './jobs.js';
export type { LiveEvent, Sound } from './live.js';
export { VERSION } from './version.js';

const BASE_URL = 'https://persianspeech.com';
/** Voice model used when only a speaker number is given. */
const USUAL_VOICE_MODEL = 'pocket-nova';

/** A path, the bytes of a file, or a Blob / File. */
export type FileInput = string | Uint8Array | ArrayBuffer | Blob;

export type NevisaOptions = {
  /** NEVISA_API_KEY when left out. */
  apiKey?: string;
  /** NEVISA_BASE_URL when left out. The address of your own server for an enterprise installation. */
  baseUrl?: string;
  /** Seconds for one request, not for a job (300). */
  timeout?: number;
  /** How often a request that is safe to repeat is sent again (3). */
  maxRetries?: number;
};

export type StartOptions = {
  /** false returns at once; call `wait()` later. */
  wait?: boolean;
  /** Seconds to wait for the result; no limit when left out. */
  timeout?: number;
  /** Other fields of the API, by their own names. */
  extra?: Record<string, unknown>;
};

export type TranscribeOptions = StartOptions & {
  /** fa when left out; see `languages()`. */
  language?: string;
  /** `nevisa-file` (the usual one), `nevisa-live` (fast) or `nevisa-fusion`. */
  engine?: 'nevisa-file' | 'nevisa-live' | 'nevisa-fusion' | (string & {});
  /** Tell the speakers apart; a number if you know how many there are. */
  speakers?: boolean | number;
  /** The time of every word. */
  wordTimes?: boolean;
  /** Spoken numbers as digits. */
  numbers?: boolean;
  /** A spoken «نقطه» as a mark. */
  punctuation?: boolean;
  /** Names as they must be written: `{ 'گویش پردازش': 'گویش‌پرداز' }`. */
  words?: Record<string, string>;
};

export type StreamOptions = {
  language?: string;
  /** Rate of your device (16000); do not resample. */
  sampleRate?: number;
  /** Persian phrases are read again by a more accurate model when they end. */
  fusion?: boolean;
  /** The pause that ends a phrase. */
  silenceSeconds?: number;
};

export type SpeakOptions = StartOptions & {
  /** An `id` of `voices()`; the usual model of the server when left out. */
  model?: string;
  /** The number of the speaker (1, 2, …) or a voice name of `voices()`. */
  voice?: number | string;
  /** A short recording to copy the voice of. Only with the consent of its owner. */
  reference?: FileInput;
};

export type OcrOptions = StartOptions & {
  /** Of a PDF, starting at 1: `'1-3'`, `'1,4'` or `[1, 4]`; all of them when left out. */
  pages?: string | number[];
  /** An `id` of `ocrEngines()`. */
  engine?: string;
};

export type TranslateOptions = StartOptions & {
  /** Language code such as fa, en, ar, tr, fr, de, es, it, ru or zh. */
  to: string;
  source?: string;
  tone?: 'formal' | 'casual';
};

export type ChatMessage = { role: 'system' | 'user' | 'assistant'; content: string };
export type ChatOptions = { maxTokens?: number; temperature?: number; extra?: Record<string, unknown> };

export type VoiceModel = { id: string; label: string; voices: string[]; voice_cloning: boolean; [field: string]: unknown };
export type Language = { code: string; name_en: string; name_fa: string; [field: string]: unknown };
export type Balance = {
  available_tokens: number;
  package: string | null;
  expires_at: string | null;
  api_rate_limit: { requests: number; reads: number } | null;
  [field: string]: unknown;
};

type Kind<T extends Job> = new (http: Http, data: JobData) => T;

const PATHS = new Map<unknown, string>([
  [Transcript, '/api/jobs/'],
  [Speech, '/api/tts/jobs/'],
  [Document, '/api/ocr/jobs/'],
  [Translation, '/api/translate/jobs/'],
]);

/**
 * The Nevisa API. Keep the key on your server: whoever has it uses your credit.
 */
export class Nevisa {
  private readonly http: Http;

  constructor({ apiKey, baseUrl, timeout = 300, maxRetries = 3 }: NevisaOptions = {}) {
    const key = (apiKey ?? process.env.NEVISA_API_KEY ?? '').trim();
    if (!key) {
      throw new AuthenticationError(`No API key. Make one at ${BASE_URL}/dashboard/account/api-keys and set NEVISA_API_KEY.`);
    }
    const base = (baseUrl || process.env.NEVISA_BASE_URL || BASE_URL).trim().replace(/\/+$/, '');
    if (!/^https?:\/\//.test(base)) throw new TypeError('baseUrl must start with https:// or http://');
    this.http = new Http(key, base, timeout, maxRetries);
  }

  // ------------------------------------------------------------ speech to text

  /** The text of a recording: a path, bytes, a Blob or an http(s) address. */
  async transcribe(audio: FileInput, options: TranscribeOptions = {}): Promise<Transcript> {
    const { language = 'fa', engine, speakers = false, wordTimes = false, numbers = false, punctuation = false } = options;
    const count = typeof speakers === 'number' ? speakers : undefined;
    const fields = {
      language,
      engine,
      diarization: Boolean(speakers),
      min_speakers: count,
      max_speakers: count,
      word_timestamps: wordTimes,
      convert_numbers: numbers,
      convert_punctuations: punctuation,
      words: options.words && JSON.stringify(Object.entries(options.words).map(([heard, write]) => ({ heard, write }))),
      ...options.extra,
    };
    const made =
      typeof audio === 'string' && /^https?:\/\//.test(audio)
        ? await this.http.json('POST', '/api/jobs/url/', { form: form({ audio_url: audio, ...fields }) })
        : await this.upload('/api/jobs/upload/', 'audio', audio, fields);
    return this.started(Transcript, made, options);
  }

  /**
   * Live text of sound that is still coming in: pieces of raw sound, mono, 16-bit signed
   * little-endian, without a WAV header. Leaving the loop closes the connection.
   */
  transcribeStream(sound: Sound, options: StreamOptions = {}): AsyncGenerator<LiveEvent, void, void> {
    const { language = 'fa', sampleRate = 16000, fusion = false, silenceSeconds } = options;
    const url = `${this.http.baseUrl.replace(/^http/, 'ws')}/api/live/v1/stream`;
    const start = { type: 'start', language, sample_rate: sampleRate, fusion, silence_seconds: silenceSeconds };
    return liveStream(url, this.http.headers, start, sound);
  }

  // ------------------------------------------------------------ text to speech

  /** Read a text aloud; `.save('hello.mp3')` writes the sound. */
  async speak(text: string, options: SpeakOptions = {}): Promise<Speech> {
    let { model, voice } = options;
    if (typeof voice === 'number') [model, voice] = await this.speaker(model, voice);
    const fields = { text, language: 'fa', model, voice, ...options.extra };
    const path = '/api/tts/jobs/synthesize/';
    const made = options.reference
      ? await this.upload(path, 'reference', options.reference, fields)
      : await this.http.json('POST', path, { form: form(fields) });
    return this.started(Speech, made, options);
  }

  /** The voice models and their speakers. */
  voices(): Promise<VoiceModel[]> {
    return this.http.json('GET', '/api/tts/jobs/models/');
  }

  private async speaker(model: string | undefined, number: number): Promise<[string, string]> {
    const offered = await this.voices();
    const ready = offered.filter((item) => item.voices?.length);
    const chosen = model
      ? offered.find((item) => item.id === model)
      : (ready.find((item) => item.id === USUAL_VOICE_MODEL) ?? ready[0]);
    if (!chosen) {
      throw new RangeError(`No voice model "${model ?? ''}". Offered: ${offered.map((item) => item.id).join(', ') || 'none'}.`);
    }
    const name = chosen.voices?.[number - 1];
    if (!name) throw new RangeError(`${chosen.id} has ${chosen.voices?.length ?? 0} speakers; ${number} is not one of them.`);
    return [chosen.id, name];
  }

  // ------------------------------------------------------------ pictures and PDF

  /** The text of a picture or a PDF. */
  async ocr(document: FileInput, options: OcrOptions = {}): Promise<Document> {
    const pages = Array.isArray(options.pages) ? options.pages.join(',') : options.pages;
    const fields = { language: 'fa', engine: options.engine, pages: pages || undefined, ...options.extra };
    return this.started(Document, await this.upload('/api/ocr/jobs/upload/', 'document', document, fields), options);
  }

  ocrEngines(): Promise<{ id: string; label: string; [field: string]: unknown }[]> {
    return this.http.json('GET', '/api/ocr/jobs/engines/');
  }

  // ------------------------------------------------------------ translation

  /** Translate a text. */
  async translate(text: string, options: TranslateOptions): Promise<Translation> {
    const json = { text, ...translationFields(options) };
    return this.started(Translation, await this.http.json('POST', '/api/translate/jobs/', { json }), options);
  }

  /** Translate a file: txt, md, docx, pdf, srt or vtt. */
  async translateFile(file: FileInput, options: TranslateOptions): Promise<Translation> {
    const made = await this.upload('/api/translate/jobs/', 'file', file, translationFields(options));
    return this.started(Translation, made, options);
  }

  // ------------------------------------------------------------ language model

  /** The answer of the language model to a question or a list of messages. */
  async chat(messages: string | ChatMessage[], options: ChatOptions = {}): Promise<string> {
    const answer = await this.http.json<{ choices: { message: { content?: string } }[] }>(
      'POST',
      '/api/llm/v1/chat/completions',
      { json: chatBody(messages, options, false) }
    );
    return answer.choices[0]?.message.content ?? '';
  }

  /** As `chat`, in pieces while it is being written. */
  async *chatStream(messages: string | ChatMessage[], options: ChatOptions = {}): AsyncGenerator<string, void, void> {
    const response = await this.http.request('POST', '/api/llm/v1/chat/completions', {
      json: chatBody(messages, options, true),
    });
    const decoder = new TextDecoder();
    let rest = '';
    try {
      for await (const chunk of response.body ?? []) {
        const lines = (rest + decoder.decode(chunk as Uint8Array, { stream: true })).split('\n');
        rest = lines.pop() ?? '';
        for (const line of lines) {
          if (!line.startsWith('data:')) continue;
          const data = line.slice(5).trim();
          if (data === '[DONE]') return;
          const event = JSON.parse(data) as { error?: unknown; choices?: { delta?: { content?: string } }[] };
          if (event.error) throw apiError(undefined, event);
          for (const choice of event.choices ?? []) if (choice.delta?.content) yield choice.delta.content;
        }
      }
    } catch (error) {
      throw error instanceof NevisaError ? error : connectionFailed(error);
    }
  }

  // ------------------------------------------------------------ account and jobs

  /** What is left in the account, its package and limits. */
  balance(): Promise<Balance> {
    return this.http.json('GET', '/api/billing/balance/');
  }

  /** The languages of `transcribe`. */
  async languages(): Promise<Language[]> {
    return (await this.http.json<{ languages: Language[] }>('GET', '/api/jobs/languages/')).languages;
  }

  /** An earlier transcript, by its key. */
  transcript(key: string): Promise<Transcript> {
    return this.existing(Transcript, key);
  }

  speech(key: string): Promise<Speech> {
    return this.existing(Speech, key);
  }

  document(key: string): Promise<Document> {
    return this.existing(Document, key);
  }

  translation(key: string): Promise<Translation> {
    return this.existing(Translation, key);
  }

  /** Your transcripts, newest first, without their segments (`refresh()` one for those). */
  transcripts(): Promise<Transcript[]> {
    return this.all(Transcript);
  }

  speeches(): Promise<Speech[]> {
    return this.all(Speech);
  }

  documents(): Promise<Document[]> {
    return this.all(Document);
  }

  /** Your translations, newest first, without their text (`refresh()` one for that). */
  translations(): Promise<Translation[]> {
    return this.all(Translation);
  }

  // ------------------------------------------------------------ inside

  private existing<T extends Job>(Type: Kind<T>, key: string): Promise<T> {
    return new Type(this.http, { job_key: key, status: 'pending' }).refresh();
  }

  private async all<T extends Job>(Type: Kind<T>): Promise<T[]> {
    const jobs = await this.http.json<JobData[]>('GET', PATHS.get(Type) as string);
    return jobs.map((data) => new Type(this.http, data));
  }

  private async started<T extends Job>(Type: Kind<T>, made: unknown, { wait = true, timeout }: StartOptions): Promise<T> {
    const job = new Type(this.http, created(made));
    return wait ? job.wait({ timeout }) : job;
  }

  private async upload(path: string, field: string, file: FileInput, fields: Record<string, unknown>): Promise<unknown> {
    const [blob, name] = await opened(file);
    const body = form(fields);
    body.append(field, blob, name);
    return this.http.json('POST', path, { form: body });
  }
}

export default Nevisa;

function translationFields({ to, source = 'auto', tone = '' as never, extra }: TranslateOptions) {
  return { target: to, source, tone, ...extra };
}

function chatBody(messages: string | ChatMessage[], { maxTokens, temperature, extra }: ChatOptions, stream: boolean) {
  return {
    messages: typeof messages === 'string' ? [{ role: 'user', content: messages }] : messages,
    max_tokens: maxTokens,
    temperature,
    stream,
    ...extra,
  };
}

function form(fields: Record<string, unknown>): FormData {
  const body = new FormData();
  for (const [name, value] of Object.entries(fields)) {
    if (value !== undefined && value !== null) body.append(name, String(value));
  }
  return body;
}

async function opened(file: FileInput): Promise<[Blob, string]> {
  if (typeof file === 'string') {
    await stat(file); // a clear ENOENT; the blob reads the file while it is sent
    return [await openAsBlob(file), basename(file)];
  }
  if (file instanceof Blob) {
    if ('name' in file && typeof file.name === 'string') return [file, file.name];
    return [file, nameOf(new Uint8Array(await file.slice(0, 16).arrayBuffer()))];
  }
  if (file instanceof Uint8Array || file instanceof ArrayBuffer) {
    const bytes = new Uint8Array(file as ArrayBuffer);
    return [new Blob([bytes]), nameOf(bytes.subarray(0, 16))];
  }
  throw new TypeError('Give a path, bytes or a Blob.');
}

const STARTS: [string, string][] = [
  ['ID3', 'mp3'],
  ['\xff\xfb', 'mp3'],
  ['\xff\xf3', 'mp3'],
  ['OggS', 'ogg'],
  ['fLaC', 'flac'],
  ['%PDF', 'pdf'],
  ['\x89PNG', 'png'],
  ['\xff\xd8', 'jpg'],
  ['\x1aE\xdf\xa3', 'webm'],
];

/** A file name for bytes that came without one: the server goes by the ending. */
function nameOf(head: Uint8Array): string {
  const text = Buffer.from(head).toString('latin1');
  if (text.startsWith('RIFF')) return text.slice(8, 12) === 'WEBP' ? 'file.webp' : 'file.wav';
  if (text.slice(4, 8) === 'ftyp') return text.slice(8, 11) === 'M4A' ? 'file.m4a' : 'file.mp4';
  const found = STARTS.find(([start]) => text.startsWith(start));
  if (!found) throw new NevisaError('The kind of file is not known from its bytes. Give a path, or a File with a name.');
  return `file.${found[1]}`;
}

/** The new job in an answer: `created` is a list, one job, or the answer is the job itself. */
function created(made: unknown): JobData {
  const answer = made as { errors?: unknown[]; created?: JobData | JobData[] } & JobData;
  if (answer?.errors?.length) throw apiError(400, answer);
  const job = answer?.created ? [answer.created].flat()[0] : answer;
  if (!job?.job_key) throw new ApiError('The server made no job.', { body: made });
  return job;
}
