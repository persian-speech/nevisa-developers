import { writeFile } from 'node:fs/promises';
import { extname } from 'node:path';

import { JobFailed, WaitTimeout } from './errors.js';
import type { Http } from './http.js';

export type JobStatus = 'pending' | 'processing' | 'completed' | 'failed' | 'canceled' | 'paused';

/** The last answer of the server, as it came. */
export type JobData = { job_key: string; status: JobStatus; [field: string]: unknown };

export type WaitOptions<T> = {
  /** Seconds to wait at most; the job goes on after that. */
  timeout?: number;
  onProgress?: (job: T) => void;
};

/** Work on the server. */
export abstract class Job {
  protected abstract readonly path: string;
  protected readonly deletePath: string = 'delete/';

  constructor(
    protected readonly http: Http,
    public data: JobData
  ) {}

  /** The key of the job: keep it to come back to the job later. */
  get key(): string {
    return this.data.job_key;
  }

  get status(): JobStatus {
    return this.data.status;
  }

  /** 0 to 100. */
  get progress(): number {
    return Number(this.data.progress ?? 0);
  }

  get error(): string {
    return String(this.data.error_message ?? '');
  }

  /** The work ended, well or not. */
  get done(): boolean {
    return this.status !== 'pending' && this.status !== 'processing';
  }

  /** Ask the server for the present state. */
  async refresh(): Promise<this> {
    this.data = await this.http.json<JobData>('GET', this.url());
    return this;
  }

  /** Wait until the job is completed. Throws `JobFailed` or, after `timeout` seconds, `WaitTimeout`. */
  async wait({ timeout, onProgress }: WaitOptions<this> = {}): Promise<this> {
    const deadline = timeout === undefined ? Infinity : Date.now() + timeout * 1000;
    let pause = 1;
    while (!this.done) {
      if (Date.now() + pause * 1000 > deadline) throw new WaitTimeout(this);
      await this.http.wait(pause);
      pause = Math.min(5, pause * 1.3);
      await this.refresh();
      onProgress?.(this);
    }
    if (this.status !== 'completed') throw new JobFailed(this);
    return this;
  }

  /** Stop the work. */
  async cancel(): Promise<this> {
    await this.http.request('POST', this.url('cancel/'));
    return this.refresh();
  }

  /** Remove the job, its file and its result from the server. */
  async delete(): Promise<void> {
    await this.http.request('DELETE', this.url(this.deletePath));
  }

  protected url(end = ''): string {
    return `${this.path}${this.key}/${end}`;
  }

  protected async download(end: string, query: Record<string, string>): Promise<Buffer> {
    const response = await this.http.request('GET', this.url(end), { query });
    return Buffer.from(await response.arrayBuffer());
  }
}

function known<T extends string>(name: string, formats: readonly T[]): T {
  if (!(formats as readonly string[]).includes(name)) {
    throw new RangeError(`Unknown format "${name}". Use one of: ${formats.join(', ')}.`);
  }
  return name as T;
}

const ending = (path: string) => extname(path).slice(1).toLowerCase();

export type Word = { text: string; start: number | null; end: number | null };

export type Segment = {
  start: number | null;
  end: number | null;
  text: string;
  /** Set with `speakers: true`. */
  speaker: string | null;
  words: Word[];
};

const TRANSCRIPT_FORMATS = ['txt', 'srt', 'vtt', 'docx', 'json', 'tsv', 'word-json', 'speaker-docx'] as const;
export type TranscriptFormat = (typeof TRANSCRIPT_FORMATS)[number];

type RawSegment = {
  start_time?: number;
  end_time?: number;
  text?: string;
  speaker?: string;
  words?: { word?: string; start?: number; end?: number }[];
};

/** The text of a recording. */
export class Transcript extends Job {
  protected readonly path = '/api/jobs/';

  get text(): string {
    return String(this.data.result_text ?? '');
  }

  /** Length of the recording in seconds. */
  get duration(): number | null {
    return (this.data.duration_seconds as number | undefined) ?? null;
  }

  get segments(): Segment[] {
    return ((this.data.segments as RawSegment[] | undefined) ?? []).map((part) => ({
      start: part.start_time ?? null,
      end: part.end_time ?? null,
      text: part.text ?? '',
      speaker: part.speaker || null,
      words: (part.words ?? []).map((w) => ({ text: w.word ?? '', start: w.start ?? null, end: w.end ?? null })),
    }));
  }

  /** The transcript as a file. */
  async export(format: TranscriptFormat = 'txt'): Promise<Buffer> {
    return this.download('export/', { format: known(format, TRANSCRIPT_FORMATS) });
  }

  /** Write the transcript to a file; the format is that of its name (`meeting.srt`). */
  async save(path: string, format?: TranscriptFormat): Promise<string> {
    await writeFile(path, await this.export(format ?? (ending(path) as TranscriptFormat)));
    return path;
  }
}

const SPEECH_FORMATS = ['mp3', 'wav'] as const;
export type SpeechFormat = (typeof SPEECH_FORMATS)[number];

/** A text read aloud. */
export class Speech extends Job {
  protected readonly path = '/api/tts/jobs/';

  /** Length of the speech in seconds. */
  get duration(): number | null {
    return (this.data.duration_seconds as number | undefined) ?? null;
  }

  /** The sound as mp3 or wav. */
  async audio(format: SpeechFormat = 'mp3'): Promise<Buffer> {
    return this.download('audio/', { format: known(format, SPEECH_FORMATS), download: '1' });
  }

  /** Write the sound to a file ending in .mp3 or .wav. */
  async save(path: string, format?: SpeechFormat): Promise<string> {
    await writeFile(path, await this.audio(format ?? (ending(path) as SpeechFormat)));
    return path;
  }
}

/** A page of a document; `number` starts at 1. */
export type Page = { number: number; text: string };

const DOCUMENT_FORMATS = ['txt', 'md', 'docx', 'json'] as const;
export type DocumentFormat = (typeof DOCUMENT_FORMATS)[number];

/** The text of a picture or a PDF. */
export class Document extends Job {
  protected readonly path = '/api/ocr/jobs/';

  get text(): string {
    return String(this.data.result_text ?? '');
  }

  get pages(): Page[] {
    const pages = (this.data.pages as { page_index?: number; text?: string }[] | undefined) ?? [];
    return pages.map((page) => ({ number: (page.page_index ?? 0) + 1, text: page.text ?? '' }));
  }

  /** The text as a file. */
  async export(format: DocumentFormat = 'txt'): Promise<Buffer> {
    return this.download('export/', { format: known(format, DOCUMENT_FORMATS) });
  }

  /** Write the text to a file; the format is that of its name (`scan.docx`). */
  async save(path: string, format?: DocumentFormat): Promise<string> {
    await writeFile(path, await this.export(format ?? (ending(path) as DocumentFormat)));
    return path;
  }
}

export type TranslationFormat = 'txt' | 'docx' | 'srt' | 'vtt';

/** A translated text or document. */
export class Translation extends Job {
  protected readonly path = '/api/translate/jobs/';
  protected override readonly deletePath = '';

  get text(): string {
    return String(this.data.result_text ?? '');
  }

  get sourceText(): string {
    return String(this.data.source_text ?? '');
  }

  /** The translation as txt or docx, or as the subtitle format (srt, vtt) that was sent. */
  async export(format: TranslationFormat = 'docx'): Promise<Buffer> {
    const own = this.data.kind;
    const formats: TranslationFormat[] = own === 'srt' || own === 'vtt' ? ['txt', 'docx', own] : ['txt', 'docx'];
    return this.download('file/', { as: known(format, formats) });
  }

  /** Write the translation to a file; the format is that of its name. */
  async save(path: string, format?: TranslationFormat): Promise<string> {
    await writeFile(path, await this.export(format ?? (ending(path) as TranslationFormat)));
    return path;
  }
}
