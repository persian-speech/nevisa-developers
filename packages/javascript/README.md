# nevisa

Persian speech to text, text to speech, OCR and translation in Node.js, with the [Nevisa](https://persianspeech.com) API. Typed, with no dependencies.

[راهنمای فارسی](https://github.com/persian-speech/nevisa-developers/blob/main/docs/fa/README.md) · [API guide](https://github.com/persian-speech/nevisa-developers/blob/main/docs/en/README.md) · [API keys](https://persianspeech.com/dashboard/account/api-keys)

```bash
npm install nevisa
export NEVISA_API_KEY=nv_YOUR_API_KEY
```

```js
import { Nevisa } from 'nevisa';

const nv = new Nevisa();

console.log((await nv.transcribe('meeting.mp3')).text);
await (await nv.speak('سلام، به نویسا خوش آمدید.', { voice: 1 })).save('hello.mp3');
console.log((await nv.ocr('scan.pdf', { pages: '1-3' })).text);
console.log((await nv.translate('Good morning', { to: 'fa' })).text);
```

Node.js 22 or newer. Make a key at [API keys](https://persianspeech.com/dashboard/account/api-keys); usage is paid from the credit of that account. This library is for your server: never put the key in a web page or an app you give to others.

## Speech to text

```js
const job = await nv.transcribe('meeting.mp3', { // a path, bytes, a Blob, or an https:// address
  speakers: true, // who said what; or the number of people
  wordTimes: true, // the time of every word
  numbers: true, // «بیست و پنج» becomes ۲۵
  words: { 'گویش پردازش': 'گویش‌پرداز' }, // how names must be written
});
for (const part of job.segments) console.log(part.start, part.speaker, part.text);
await job.save('meeting.srt'); // .txt .srt .vtt .docx .json .tsv
```

`language: 'en'` and other codes of `nv.languages()` work too. `engine` is `nevisa-file`, `nevisa-live` (fast) or `nevisa-fusion`.

### Live

```js
for await (const event of nv.transcribeStream(sound)) {
  if (event.type === 'final') console.log(event.text);
}
```

`sound` is any iterable or stream of raw sound: mono, 16-bit, `sampleRate: 16000` unless you say otherwise, without a WAV header. A `partial` text replaces the one before it; a `final` text stays.

## Text to speech

```js
for (const model of await nv.voices()) console.log(model.id, model.label, model.voices.length);

const speech = await nv.speak('سلام', { model: 'ariana-neda', voice: 2 });
const mp3 = await speech.audio(); // a Buffer
```

`voice` is the number of the speaker. `reference` (a recording) copies a voice, for models with `voice_cloning`. Only use a voice with the consent of its owner.

## Pictures, PDF and translation

```js
await (await nv.ocr('letter.jpg')).save('letter.docx');
await (await nv.translateFile('film.srt', { to: 'fa' })).save('film.fa.srt');
```

## Language model

```js
console.log(await nv.chat('در یک جمله بگو یادگیری ماشین چیست.'));
for await (const piece of nv.chatStream('یک شعر کوتاه بنویس.')) process.stdout.write(piece);
```

The address `https://persianspeech.com/api/llm/v1` also works with the `openai` package and your Nevisa key.

## Long work

Each call waits for the result. To go on in the meantime:

```js
const started = await nv.transcribe('long.mp3', { wait: false });
await saveSomewhere(started.key);

const job = await nv.transcript(key); // later, also in another process
console.log(job.status, job.progress); // processing 40
await job.wait({ timeout: 600, onProgress: ({ progress }) => console.log(progress) });
await job.delete(); // the file and the result, from the server
```

`nv.speech(key)`, `nv.document(key)` and `nv.translation(key)` do the same, and `nv.transcripts()` and the others list your jobs.

## Errors

```js
import { NevisaError, NotEnoughCredit } from 'nevisa';

try {
  await nv.transcribe('meeting.mp3');
} catch (error) {
  if (error instanceof NotEnoughCredit) buyMore();
  else if (error instanceof NevisaError) console.error(error.message);
  else throw error;
}
```

| Error | Meaning |
|---|---|
| `AuthenticationError` | The key is missing, wrong or revoked |
| `NotEnoughCredit` | No tokens are left |
| `RateLimited` | Too many requests in a minute, also after waiting; see `retryAfter` |
| `PermissionDenied` | The service is off, or too many of your jobs are waiting |
| `ServiceUnavailable` | The server cannot answer now |
| `ConnectionFailed` | The server was not reached |
| `JobFailed` | The job ended without a result; see `error.job` |
| `WaitTimeout` | `timeout` passed; the job goes on, call `error.job.wait()` again |

When the limit of a minute is reached, the library waits and sends the request again. Reading is also repeated after a network problem. A request that may already have started a job is not, so nothing is charged twice.

`nv.balance()` tells what is left.

## Your own server

For an enterprise installation give its address: `new Nevisa({ baseUrl: 'https://nevisa.example.ir' })` or `NEVISA_BASE_URL`.

## License

MIT, for this library. The service has its own terms at [persianspeech.com](https://persianspeech.com).
