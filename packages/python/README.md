# nevisa

Persian speech to text, text to speech, OCR and translation in Python, with the [Nevisa](https://persianspeech.com) API.

[راهنمای فارسی](https://github.com/persian-speech/nevisa-developers/blob/main/docs/fa/README.md) · [API guide](https://github.com/persian-speech/nevisa-developers/blob/main/docs/en/README.md) · [API keys](https://persianspeech.com/dashboard/account/api-keys)

```bash
pip install nevisa
export NEVISA_API_KEY=nv_YOUR_API_KEY
```

```python
from nevisa import Nevisa

nv = Nevisa()

print(nv.transcribe("meeting.mp3").text)
nv.speak("سلام، به نویسا خوش آمدید.", voice=1).save("hello.mp3")
print(nv.ocr("scan.pdf", pages="1-3").text)
print(nv.translate("Good morning", to="fa").text)
```

Python 3.10 or newer. Make a key at [API keys](https://persianspeech.com/dashboard/account/api-keys); usage is paid from the credit of that account. Keep the key on your server, never in an app or a web page you give to others.

## Speech to text

```python
job = nv.transcribe(
    "meeting.mp3",          # a path, bytes, an open file, or an https:// address
    speakers=True,          # who said what; or the number of people
    word_times=True,        # the time of every word
    numbers=True,           # «بیست و پنج» becomes ۲۵
    words={"گویش پردازش": "گویش‌پرداز"},  # how names must be written
)
for part in job.segments:
    print(part.start, part.speaker, part.text)
job.save("meeting.srt")     # .txt .srt .vtt .docx .json .tsv
```

`language="en"` and other codes of `nv.languages()` work too. `engine` is `nevisa-file`, `nevisa-live` (fast) or `nevisa-fusion`.

### Live

```python
for event in nv.transcribe_stream(chunks):
    print(event.text, end="\n" if event.is_final else "\r")
```

`chunks` is any iterable of raw sound: mono, 16-bit, `sample_rate=16000` unless you say otherwise, without a WAV header. A `partial` text replaces the one before it; a `final` text stays.

With `pip install "nevisa[mic]"` the microphone is one line: `for event in nv.listen(): ...`

## Text to speech

```python
for model in nv.voices():
    print(model["id"], model["label"], len(model["voices"]))

nv.speak("سلام", model="ariana-neda", voice=2).save("hello.wav")
nv.speak("سلام", model="ariana-neda", reference="my-voice.wav").save("mine.mp3")
```

`voice` is the number of the speaker. `reference` copies a voice, for models with `voice_cloning`. Only use a voice with the consent of its owner.

## Pictures, PDF and translation

```python
nv.ocr("letter.jpg").save("letter.docx")
nv.translate(file="film.srt", to="fa").save("film.fa.srt")
```

## Language model

```python
print(nv.chat("در یک جمله بگو یادگیری ماشین چیست."))
for piece in nv.chat_stream("یک شعر کوتاه بنویس."):
    print(piece, end="")
```

The address `https://persianspeech.com/api/llm/v1` also works with the `openai` package and your Nevisa key.

## Long work

Each call waits for the result. To go on in the meantime:

```python
job = nv.transcribe("long.mp3", wait=False)
save_somewhere(job.key)

job = nv.transcript(key)            # later, also in another process
job.refresh()
print(job.status, job.progress)     # processing 40.0
job.wait(timeout=600)
job.delete()                        # the file and the result, from the server
```

`nv.speech(key)`, `nv.document(key)` and `nv.translation(key)` do the same, and `nv.transcripts()` and the others list your jobs.

## Errors

```python
from nevisa import NevisaError, NotEnoughCredit, RateLimited

try:
    job = nv.transcribe("meeting.mp3")
except NotEnoughCredit:
    ...
except NevisaError as error:
    print(error)
```

| Error | Meaning |
|---|---|
| `AuthenticationError` | The key is missing, wrong or revoked |
| `NotEnoughCredit` | No tokens are left |
| `RateLimited` | Too many requests in a minute, also after waiting; see `retry_after` |
| `PermissionDenied` | The service is off, or too many of your jobs are waiting |
| `ServiceUnavailable` | The server cannot answer now |
| `ConnectionFailed` | The server was not reached |
| `JobFailed` | The job ended without a result; see `error.job` |
| `WaitTimeout` | `timeout` passed; the job goes on, call `error.job.wait()` again |

When the limit of a minute is reached, the library waits and sends the request again. Reading is also repeated after a network problem. A request that may already have started a job is not, so nothing is charged twice.

`nv.balance()` tells what is left. The client can be used from several threads; in async code, call it with `asyncio.to_thread`.

## Command line

```bash
nevisa transcribe meeting.mp3 -o meeting.srt
nevisa speak "سلام دنیا" --voice 1 -o hello.mp3
nevisa ocr scan.pdf --pages 1-3
nevisa translate film.srt --to fa -o film.fa.srt
nevisa listen
```

## Your own server

For an enterprise installation give its address: `Nevisa(base_url="https://nevisa.example.ir")` or `NEVISA_BASE_URL`.

## License

MIT, for this library. The service has its own terms at [persianspeech.com](https://persianspeech.com).
