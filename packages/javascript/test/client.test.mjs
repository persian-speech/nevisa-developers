// The client against a small server that answers as the platform does.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, beforeEach, test } from 'node:test';

import * as nevisa from '../dist/index.js';

const KEY = 'nv_test';
let calls, script, state, live, server, base, dir, file, nv, waits;

const field = (name, call = 0) =>
  calls.at(call).body.match(new RegExp(`name="${name}"[^\\r]*\\r\\n(?:Content-[^\\r]*\\r\\n)*\\r\\n([\\s\\S]*?)\\r\\n--`))?.[1];

function answer(req, res, body) {
  const send = (status, data, headers = {}) => {
    res.writeHead(status, { 'Content-Type': 'application/json', ...headers });
    res.end(typeof data === 'string' ? data : JSON.stringify(data));
  };
  calls.push({ method: req.method, url: req.url, headers: req.headers, body });
  if (req.headers['x-api-key'] !== KEY) return send(401, { detail: 'Invalid API key.' });
  if (script.length) return send(...script.shift());
  const [path] = req.url.split('?');
  if (req.method === 'DELETE') return res.writeHead(204).end();
  if (path === '/api/tts/jobs/models/') {
    return send(200, [{ id: 'ariana-neda', voices: ['karimi', 'sara'] }, { id: 'pocket-nova', voices: ['a', 'b', 'c'] }]);
  }
  if (path === '/api/llm/v1/chat/completions') {
    if (!JSON.parse(body).stream) return send(200, { choices: [{ message: { content: 'سلام' } }] });
    const whole = Buffer.from(
      ['سلا', undefined, 'م'].map((content) => `data: ${JSON.stringify({ choices: [{ delta: { content } }] })}\n\n`).join('') +
        'data: [DONE]\n\n'
    );
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.write(whole.subarray(0, 41)); // in the middle of a letter
    return setTimeout(() => res.end(whole.subarray(41)), 20);
  }
  if (req.method === 'POST' && /\/(upload|jobs|synthesize|url)\/$/.test(path)) {
    const job = { job_key: 'k1', status: 'pending', progress: 0 };
    if (path.includes('/translate/') || path.endsWith('/url/')) return send(201, job);
    return send(201, { created: path.includes('/tts/') ? job : [job], errors: [] });
  }
  if (/\/(export|file|audio)\/$/.test(path)) return send(200, `FILE ${req.url}`);
  if (path.endsWith('/k1/')) {
    return send(200, {
      job_key: 'k1', status: 'completed', progress: 100, result_text: 'متن', source_text: 'text', duration_seconds: 3.5, kind: 'srt',
      segments: [{ start_time: 0, end_time: 1.5, text: 'متن', speaker: 'SPEAKER_00', words: [{ word: 'متن', start: 0.1, end: 1.2 }] }],
      pages: [{ page_index: 3, text: 'صفحه' }], ...state,
    });
  }
  if (path.endsWith('/jobs/')) return send(200, [{ job_key: 'k1', status: 'completed' }, { job_key: 'k2', status: 'failed' }]);
  return send(404, { detail: 'Not found.' });
}

// Just enough of a WebSocket server for the live test.
function upgrade(req, socket) {
  live.path = req.url;
  live.key = req.headers['x-api-key'];
  const accept = createHash('sha1').update(`${req.headers['sec-websocket-key']}258EAFA5-E914-47DA-95CA-C5AB0DC85B11`).digest('base64');
  socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
  const frame = (code, data) => socket.write(Buffer.concat([Buffer.from([0x80 | code, data.length]), data]));
  const say = (message) => frame(1, Buffer.from(JSON.stringify(message)));
  const close = (code) => {
    frame(8, Buffer.from([code >> 8, code & 255]));
    socket.end();
  };
  socket.on('error', () => {});
  if (live.mode === 'key') return close(4401);
  if (live.mode === 'limit') {
    say({ type: 'error', code: 'rate_limited', detail: 'Slow', retry_after: 9 });
    return close(4429);
  }
  let rest = Buffer.alloc(0);
  socket.on('data', (data) => {
    rest = Buffer.concat([rest, data]);
    while (rest.length >= 6) {
      let size = rest[1] & 127;
      let at = 2;
      if (size === 126) { size = rest.readUInt16BE(2); at = 4; }
      if (rest.length < at + 4 + size) return;
      const mask = rest.subarray(at, at + 4);
      const body = Buffer.from(rest.subarray(at + 4, at + 4 + size)).map((byte, i) => byte ^ mask[i % 4]);
      const code = rest[0] & 15;
      rest = rest.subarray(at + 4 + size);
      if (code === 8) { live.closed = true; socket.end(); return; }
      if (code === 2) {
        live.audio.push(body);
        if (live.mode === 'credit') say({ type: 'usage_exhausted', detail: 'No time is left.' });
        if (live.mode === 'talkative') say({ type: 'partial', text: 'سل', utterance: 0 });
        continue;
      }
      const message = JSON.parse(body);
      if (message.type === 'start') { live.start = message; say({ type: 'started' }); }
      if (message.type === 'stop') {
        say({ type: 'partial', text: 'سل', utterance: 0 });
        say({ type: 'final', text: 'سلام', utterance: 0, segment: { start_time: 0.2, end_time: 1 } });
        say({ type: 'done', text: 'سلام' });
      }
    }
  });
}

before(async () => {
  server = createServer((req, res) => {
    const parts = [];
    req.on('data', (part) => parts.push(part)).on('end', () => answer(req, res, Buffer.concat(parts).toString()));
  }).on('upgrade', upgrade);
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  base = `http://127.0.0.1:${server.address().port}`;
  dir = await mkdtemp(join(tmpdir(), 'nevisa-'));
  file = join(dir, 'جلسه.wav');
  await writeFile(file, 'RIFFsound');
});

after(async () => {
  server.closeAllConnections();
  server.close();
  await rm(dir, { recursive: true });
});

beforeEach(() => {
  [calls, script, state, waits] = [[], [], {}, []];
  live = { mode: 'ok', audio: [] };
  nv = new nevisa.Nevisa({ apiKey: KEY, baseUrl: `${base}/` });
  nv.http.pause = async (seconds) => waits.push(seconds);
});

test('transcribe waits and reads the result', async () => {
  const job = await nv.transcribe(file, {
    speakers: 2, words: { 'گویش پردازش': 'گویش‌پرداز' }, extra: { english_digits: true },
  });
  assert.deepEqual([job.text, job.duration, job.status, job.done], ['متن', 3.5, 'completed', true]);
  assert.deepEqual(job.segments, [
    { start: 0, end: 1.5, text: 'متن', speaker: 'SPEAKER_00', words: [{ text: 'متن', start: 0.1, end: 1.2 }] },
  ]);
  const sent = ['diarization', 'min_speakers', 'max_speakers', 'english_digits', 'word_timestamps', 'engine', 'audio'];
  assert.deepEqual(sent.map((name) => field(name)), ['true', '2', '2', 'true', 'false', undefined, 'RIFFsound']);
  assert.deepEqual(JSON.parse(field('words')), [{ heard: 'گویش پردازش', write: 'گویش‌پرداز' }]);
  assert.match(calls[0].headers['user-agent'], /^nevisa-js\//);
});

test('transcribe an address', async () => {
  await nv.transcribe('https://example.com/a.mp3');
  assert.equal(calls[0].url, '/api/jobs/url/');
  assert.equal(field('audio_url'), 'https://example.com/a.mp3');
});

test('kinds of file', async () => {
  await nv.transcribe(Buffer.from('ID3sound'), { wait: false });
  assert.match(calls[0].body, /filename="file.mp3"/);
  await nv.transcribe(new File(['x'], 'a.ogg'), { wait: false });
  assert.match(calls[1].body, /filename="a.ogg"/);
  await nv.ocr(new Blob(['%PDF-1.7']), { wait: false });
  assert.match(calls[2].body, /filename="file.pdf"/);
  await assert.rejects(nv.transcribe(Buffer.from('what is this?')), nevisa.NevisaError);
  await assert.rejects(nv.transcribe(12), TypeError);
  await assert.rejects(nv.transcribe('no-such-file.mp3'), { code: 'ENOENT' });
});

test('save and export', async () => {
  const job = await nv.transcript('k1');
  const path = await job.save(join(dir, 'a.srt'));
  assert.equal(await readFile(path, 'utf8'), 'FILE /api/jobs/k1/export/?format=srt');
  await assert.rejects(job.save('a.xyz'), RangeError);
  assert.match(String(await (await nv.translation('k1')).export('srt')), /as=srt/);
  assert.match(String(await (await nv.document('k1')).export('md')), /format=md/);
});

test('speak', async () => {
  const speech = await nv.speak('سلام', { voice: 2 });
  assert.equal(String(await speech.audio()), 'FILE /api/tts/jobs/k1/audio/?format=mp3&download=1');
  assert.deepEqual([field('model', 1), field('voice', 1)], ['pocket-nova', 'b']);
  await nv.speak('سلام', { model: 'ariana-neda', reference: file, wait: false });
  assert.equal(field('reference', -1), 'RIFFsound');
  for (const options of [{ voice: 9 }, { voice: 0 }, { model: 'ariana-neda', voice: 3 }, { model: 'none', voice: 1 }]) {
    await assert.rejects(nv.speak('سلام', options), RangeError);
  }
});

test('ocr and translation', async () => {
  const document = await nv.ocr(Buffer.from('%PDF'), { pages: [1, 4] });
  assert.equal(field('pages'), '1,4');
  assert.deepEqual(document.pages, [{ number: 4, text: 'صفحه' }]);
  assert.equal((await nv.translate('Hello', { to: 'fa' })).text, 'متن');
  assert.deepEqual(JSON.parse(calls.at(-2).body), { text: 'Hello', target: 'fa', source: 'auto', tone: '' });
  const job = await nv.translateFile(file, { to: 'en' });
  assert.equal(field('target', -2), 'en');
  await job.delete();
  assert.deepEqual([calls.at(-1).method, calls.at(-1).url], ['DELETE', '/api/translate/jobs/k1/']);
});

test('chat', async () => {
  assert.equal(await nv.chat('سلام', { maxTokens: 5 }), 'سلام');
  assert.deepEqual(JSON.parse(calls[0].body), { messages: [{ role: 'user', content: 'سلام' }], max_tokens: 5, stream: false });
  assert.equal((await Array.fromAsync(nv.chatStream('سلام'))).join(''), 'سلام');
  script = [[402, { error: { message: 'No credit', code: 'insufficient_credit' } }]];
  await assert.rejects(Array.fromAsync(nv.chatStream('سلام')), nevisa.NotEnoughCredit);
});

test('lists and delete', async () => {
  const jobs = await nv.transcripts();
  assert.deepEqual(jobs.map((job) => job.key), ['k1', 'k2']);
  await jobs[0].delete();
  assert.equal(calls.at(-1).url, '/api/jobs/k1/delete/');
});

test('failed and unfinished jobs', async () => {
  state = { status: 'failed', error_message: 'Broken file.' };
  await assert.rejects(nv.transcribe(file), (error) => error instanceof nevisa.JobFailed && error.message === 'Broken file.' && error.job.key === 'k1');
  state = { status: 'processing' };
  await assert.rejects(nv.transcribe(file, { timeout: 0 }), (error) => error instanceof nevisa.WaitTimeout && error.job.key === 'k1');
});

test('errors say what is wrong', async () => {
  const refusal = { file: 'a', error: 'Too long.', code: 'duration_exceeded' };
  script = [[201, { created: [], errors: [refusal] }]];
  await assert.rejects(nv.transcribe(file), { name: 'ApiError', message: 'Too long.', code: 'duration_exceeded' });
  script = [[400, { created: [], errors: [{ ...refusal, code: 'usage_exceeded' }] }]];
  await assert.rejects(nv.transcribe(file), nevisa.NotEnoughCredit);
  for (const [status, body, name, message] of [
    [403, { error: 'Off', code: 'section_disabled' }, 'PermissionDenied', 'Off'],
    [404, { detail: 'Not found.' }, 'NotFound', 'Not found.'],
    [402, { error: 'No credit' }, 'NotEnoughCredit', 'No credit'],
    [400, { target: ['Choose two languages.'] }, 'ApiError', 'target: Choose two languages.'],
  ]) {
    script = [[status, body]];
    await assert.rejects(nv.balance(), { name, message, status });
  }
  await assert.rejects(new nevisa.Nevisa({ apiKey: 'nv_wrong', baseUrl: base }).balance(), nevisa.AuthenticationError);
  assert.throws(() => new nevisa.Nevisa({ apiKey: '' }), nevisa.AuthenticationError);
});

test('waits when over the limit', async () => {
  const limited = [429, { code: 'rate_limited', error: 'Slow down' }, { 'Retry-After': '7' }];
  script = [limited];
  await nv.transcribe(file, { wait: false });
  assert.deepEqual(waits, [7]);
  assert.equal(field('audio', 1), 'RIFFsound'); // the whole file again
  script = Array(9).fill(limited);
  await assert.rejects(nv.balance(), { name: 'RateLimited', retryAfter: 7 });
});

test('a POST is not sent twice, a GET is', async () => {
  script = [[503, { error: 'Busy' }]];
  await assert.rejects(nv.transcribe(file), nevisa.ServiceUnavailable);
  assert.equal(calls.length, 1);
  script = [[503, { error: 'Busy' }], [502, '<html>', { 'Content-Type': 'text/html' }]];
  assert.equal((await nv.transcript('k1')).text, 'متن');
});

test('the key does not follow a redirect', async () => {
  script = [[302, '', { Location: 'https://elsewhere.example/' }]];
  await assert.rejects(nv.balance(), /elsewhere/);
});

test('no server', async () => {
  const lost = new nevisa.Nevisa({ apiKey: KEY, baseUrl: 'http://127.0.0.1:9', maxRetries: 0 });
  await assert.rejects(lost.balance(), nevisa.ConnectionFailed);
  await assert.rejects(Array.fromAsync(lost.transcribeStream([])), nevisa.ConnectionFailed);
});

test('live', async () => {
  const sound = [Buffer.alloc(3200, 1), Buffer.alloc(80_000, 2)];
  const events = await Array.fromAsync(nv.transcribeStream(sound, { fusion: true, sampleRate: 48000, silenceSeconds: 1 }));
  assert.deepEqual(events.map(({ type, text, end }) => [type, text, end]), [['partial', 'سل', null], ['final', 'سلام', 1]]);
  assert.ok(Buffer.concat(live.audio).equals(Buffer.concat(sound)));
  assert.deepEqual([live.path, live.key], ['/api/live/v1/stream', KEY]);
  assert.deepEqual(live.start, { type: 'start', language: 'fa', sample_rate: 48000, fusion: true, silence_seconds: 1 });
});

test('live refusals', async () => {
  for (const [mode, name] of [['key', 'AuthenticationError'], ['limit', 'RateLimited'], ['credit', 'NotEnoughCredit']]) {
    live = { mode, audio: [] };
    await assert.rejects(Array.fromAsync(nv.transcribeStream([Buffer.alloc(800)])), { name });
  }
  live = { mode: 'ok', audio: [] };
  const broken = (function* () {
    yield Buffer.alloc(800);
    throw new Error('microphone gone');
  })();
  await assert.rejects(Array.fromAsync(nv.transcribeStream(broken)), /microphone gone/);
});

test('leaving a live loop closes the connection', async () => {
  live.mode = 'talkative';
  const endless = (async function* () {
    while (true) {
      yield Buffer.alloc(3200);
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
  })();
  for await (const event of nv.transcribeStream(endless)) {
    assert.equal(event.text, 'سل');
    break;
  }
  await new Promise((resolve) => setTimeout(resolve, 100));
  assert.equal(live.closed, true);
});

test('the version is that of the package', async () => {
  const { version } = JSON.parse(await readFile(new URL('../package.json', import.meta.url), 'utf8'));
  assert.equal(nevisa.VERSION, version);
});
