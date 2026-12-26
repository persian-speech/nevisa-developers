from __future__ import annotations

import json
import os
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Any, TypeVar, Union

import httpx

from . import _live
from ._errors import ApiError, AuthenticationError, NevisaError, api_error
from ._http import Http
from ._live import LiveEvent
from ._results import Document, Job, Speech, Transcript, Translation

File = Union[str, "os.PathLike[str]", bytes, IO[bytes]]
J = TypeVar("J", bound=Job)

BASE_URL = "https://persianspeech.com"
#: Voice model used when only a speaker number is given.
USUAL_VOICE_MODEL = "pocket-nova"


class Nevisa:
    """The Nevisa API.

    ``api_key`` and ``base_url`` fall back to NEVISA_API_KEY and NEVISA_BASE_URL. Give the address
    of your own server for an enterprise installation. ``timeout`` is for one request, not for a job.
    Keep the key on your server: whoever has it uses your credit.
    """

    def __init__(self, api_key: str | None = None, *, base_url: str | None = None, timeout: float = 300.0,
                 max_retries: int = 3, transport: httpx.BaseTransport | None = None):
        key = (api_key or os.environ.get("NEVISA_API_KEY") or "").strip()
        if not key:
            raise AuthenticationError(
                f"No API key. Make one at {BASE_URL}/dashboard/account/api-keys and set NEVISA_API_KEY.")
        base = (base_url or os.environ.get("NEVISA_BASE_URL") or BASE_URL).strip().rstrip("/")
        if not base.startswith(("https://", "http://")):
            raise ValueError("base_url must start with https:// or http://")
        self._http = Http(key, base, timeout, max_retries, transport)

    def __enter__(self) -> Nevisa:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # ------------------------------------------------------------ speech to text

    def transcribe(
        self,
        audio: File,
        *,
        language: str = "fa",
        engine: str | None = None,
        speakers: bool | int = False,
        word_times: bool = False,
        numbers: bool = False,
        punctuation: bool = False,
        words: dict[str, str] | None = None,
        wait: bool = True,
        timeout: float | None = None,
        **options: Any,
    ) -> Transcript:
        """The text of a recording: a path, bytes, an open file or an http(s) address.

        engine: ``nevisa-file`` (the usual one), ``nevisa-live`` (fast) or ``nevisa-fusion``.
        speakers: tell the speakers apart; a number if you know how many there are.
        word_times: the time of every word.
        numbers, punctuation: write spoken numbers as digits, and a spoken «نقطه» as a mark.
        words: names as they must be written, ``{"گویش پردازش": "گویش‌پرداز"}``.
        wait: False returns at once; call ``wait()`` later.
        options: other fields of the API, such as ``english_digits=True``.
        """
        fields: dict[str, Any] = {"language": language, "diarization": bool(speakers), "word_timestamps": word_times,
                                  "convert_numbers": numbers, "convert_punctuations": punctuation, **options}
        if engine:
            fields["engine"] = engine
        if speakers and not isinstance(speakers, bool):
            fields["min_speakers"] = fields["max_speakers"] = speakers
        if words is not None:
            fields["words"] = json.dumps([{"heard": h, "write": w} for h, w in words.items()], ensure_ascii=False)
        if isinstance(audio, str) and audio.startswith(("https://", "http://")):
            made = self._http.json("POST", "/api/jobs/url/", data=_form({"audio_url": audio, **fields}))
        else:
            made = self._upload("/api/jobs/upload/", "audio", audio, fields)
        return self._start(Transcript, made, wait, timeout)

    def transcribe_stream(
        self,
        audio: Iterable[bytes],
        *,
        language: str = "fa",
        sample_rate: int = 16000,
        fusion: bool = False,
        **options: Any,
    ) -> Iterator[LiveEvent]:
        """Live text of sound that is still coming in.

        audio: pieces of raw sound (mono, 16-bit signed little-endian, without a WAV header) at
        ``sample_rate``. Send the rate of your device; do not resample. The events come while you
        iterate; leaving the loop closes the connection.
        fusion: Persian phrases are read again by a more accurate model when they end.
        options: ``silence_seconds`` (pause that ends a phrase) and other fields of the start message.
        """
        url = self._http.base_url.replace("http", "ws", 1) + "/api/live/v1/stream"
        start = {"type": "start", "language": language, "sample_rate": sample_rate, "fusion": fusion, **options}
        return _live.stream(url, self._http.auth, self._http.user_agent, start, audio)

    def listen(
        self, *, sample_rate: int = 16000, device: int | str | None = None, **options: Any
    ) -> Iterator[LiveEvent]:
        """Live text of the microphone. Needs ``pip install 'nevisa[mic]'``."""
        return self.transcribe_stream(_live.microphone(sample_rate, device), sample_rate=sample_rate, **options)

    # ------------------------------------------------------------ text to speech

    def speak(
        self,
        text: str,
        *,
        model: str | None = None,
        voice: int | str | None = None,
        reference: File | None = None,
        wait: bool = True,
        timeout: float | None = None,
        **options: Any,
    ) -> Speech:
        """Read a text aloud; ``.save("hello.mp3")`` writes the sound.

        model: an ``id`` of ``voices()``; empty is the usual model of the server.
        voice: the number of the speaker (1, 2, …) or a voice name of ``voices()``.
        reference: a short recording to copy the voice of. Only with the consent of its owner.
        """
        fields: dict[str, Any] = {"text": text, "language": "fa", **options}
        if isinstance(voice, int):
            model, voice = self._speaker(model, voice)
        if model:
            fields["model"] = model
        if voice:
            fields["voice"] = voice
        path = "/api/tts/jobs/synthesize/"
        if reference is None:
            made = self._http.json("POST", path, data=_form(fields))
        else:
            made = self._upload(path, "reference", reference, fields)
        return self._start(Speech, made, wait, timeout)

    def voices(self) -> list[dict[str, Any]]:
        """The voice models: ``id``, ``label``, ``voices``, ``voice_cloning``."""
        models: list[dict[str, Any]] = self._http.json("GET", "/api/tts/jobs/models/")
        return models

    def _speaker(self, model: str | None, number: int) -> tuple[str, str]:
        offered = {m["id"]: m for m in self.voices()}
        if model is None:
            with_voices = [i for i, m in offered.items() if m.get("voices")]
            model = USUAL_VOICE_MODEL if USUAL_VOICE_MODEL in with_voices else next(iter(with_voices), "")
        if model not in offered:
            raise ValueError(f"No voice model {model!r}. Offered: {', '.join(offered) or 'none'}.")
        names = offered[model].get("voices") or []
        if not 1 <= number <= len(names):
            raise ValueError(f"{model} has {len(names)} speakers; {number} is not one of them.")
        return model, names[number - 1]

    # ------------------------------------------------------------ pictures and PDF

    def ocr(
        self,
        document: File,
        *,
        pages: str | Sequence[int] | None = None,
        engine: str | None = None,
        wait: bool = True,
        timeout: float | None = None,
        **options: Any,
    ) -> Document:
        """The text of a picture or a PDF.

        pages: of a PDF, starting at 1: ``"1-3"``, ``"1,4"`` or ``[1, 4]``; empty is all of them.
        engine: an ``id`` of ``ocr_engines()``.
        """
        fields: dict[str, Any] = {"language": "fa", **options}
        if engine:
            fields["engine"] = engine
        if pages:
            fields["pages"] = pages if isinstance(pages, str) else ",".join(str(p) for p in pages)
        return self._start(Document, self._upload("/api/ocr/jobs/upload/", "document", document, fields), wait, timeout)

    def ocr_engines(self) -> list[dict[str, Any]]:
        engines: list[dict[str, Any]] = self._http.json("GET", "/api/ocr/jobs/engines/")
        return engines

    # ------------------------------------------------------------ translation

    def translate(
        self,
        text: str | None = None,
        *,
        to: str,
        file: File | None = None,
        source: str = "auto",
        tone: str = "",
        wait: bool = True,
        timeout: float | None = None,
        **options: Any,
    ) -> Translation:
        """Translate a text or a file (txt, md, docx, pdf, srt, vtt).

        to, source: a language code such as fa, en, ar, tr, fr, de, es, it, ru or zh.
        tone: ``formal``, ``casual`` or empty.
        """
        if (text is None) == (file is None):
            raise ValueError("Give either a text or file=.")
        fields: dict[str, Any] = {"target": to, "source": source, "tone": tone, **options}
        path = "/api/translate/jobs/"
        if file is None:
            made = self._http.json("POST", path, json={"text": text, **fields})
        else:
            made = self._upload(path, "file", file, fields)
        return self._start(Translation, made, wait, timeout)

    # ------------------------------------------------------------ language model

    def chat(self, messages: str | Sequence[dict[str, str]], *, max_tokens: int | None = None,
             temperature: float | None = None, **options: Any) -> str:
        """The answer of the language model to a question, or to a list of messages
        (``{"role": "user", "content": "…"}``)."""
        answer = self._http.json("POST", "/api/llm/v1/chat/completions",
                                 json=_chat(messages, max_tokens, temperature, options, stream=False))
        return answer["choices"][0]["message"].get("content") or ""

    def chat_stream(self, messages: str | Sequence[dict[str, str]], *, max_tokens: int | None = None,
                    temperature: float | None = None, **options: Any) -> Iterator[str]:
        """As ``chat``, in pieces while it is being written."""
        with self._http.stream("POST", "/api/llm/v1/chat/completions",
                               json=_chat(messages, max_tokens, temperature, options, stream=True)) as response:
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                event = json.loads(data)
                if event.get("error"):
                    raise api_error(None, event)
                for choice in event.get("choices") or []:
                    piece = (choice.get("delta") or {}).get("content")
                    if piece:
                        yield piece

    # ------------------------------------------------------------ account and jobs

    def balance(self) -> dict[str, Any]:
        """What is left: ``available_tokens``, ``package``, ``expires_at``, ``api_rate_limit``, ``token_rates``."""
        balance: dict[str, Any] = self._http.json("GET", "/api/billing/balance/")
        return balance

    def languages(self) -> list[dict[str, Any]]:
        """The languages of ``transcribe``: ``code``, ``name_en``, ``name_fa``."""
        languages: list[dict[str, Any]] = self._http.json("GET", "/api/jobs/languages/")["languages"]
        return languages

    def transcript(self, key: str) -> Transcript:
        """An earlier transcript, by its key."""
        return self._get(Transcript, key)

    def speech(self, key: str) -> Speech:
        return self._get(Speech, key)

    def document(self, key: str) -> Document:
        return self._get(Document, key)

    def translation(self, key: str) -> Translation:
        return self._get(Translation, key)

    def transcripts(self) -> list[Transcript]:
        """Your transcripts, newest first, without their segments (``refresh()`` one for those)."""
        return self._all(Transcript)

    def speeches(self) -> list[Speech]:
        return self._all(Speech)

    def documents(self) -> list[Document]:
        return self._all(Document)

    def translations(self) -> list[Translation]:
        """Your translations, newest first, without their text (``refresh()`` one for that)."""
        return self._all(Translation)

    # ------------------------------------------------------------ inside

    def _get(self, kind: type[J], key: str) -> J:
        return kind(self._http, {"job_key": key, "status": "pending"}).refresh()

    def _all(self, kind: type[J]) -> list[J]:
        return [kind(self._http, item) for item in self._http.json("GET", kind._path)]

    def _start(self, kind: type[J], made: Any, wait: bool, timeout: float | None) -> J:
        job = kind(self._http, _created(made))
        return job.wait(timeout) if wait else job

    def _upload(self, path: str, field: str, file: File, fields: dict[str, Any]) -> Any:
        with _opened(file) as (name, content):
            return self._http.json("POST", path, data=_form(fields), files={field: (name, content)})


def _form(fields: dict[str, Any]) -> dict[str, str]:
    """Form fields: true/false in small letters, nothing for None."""
    return {
        name: str(value).lower() if isinstance(value, bool) else str(value)
        for name, value in fields.items() if value is not None
    }


@contextmanager
def _opened(file: File) -> Iterator[tuple[str, Any]]:
    if isinstance(file, (bytes, bytearray)):
        yield _name(bytes(file[:16])), bytes(file)
    elif isinstance(file, (str, os.PathLike)):
        path = Path(file)
        with path.open("rb") as handle:
            yield path.name, handle
    elif hasattr(file, "read"):
        name = getattr(file, "name", None)
        if isinstance(name, str):
            yield Path(name).name, file
        else:
            with _opened(file.read()) as named:
                yield named
    else:
        raise TypeError("Give a path, bytes or a file opened with 'rb'.")


def _name(head: bytes) -> str:
    """A file name for bytes that came without one: the server goes by the ending."""
    if head[:4] == b"RIFF":
        return "file.webp" if head[8:12] == b"WEBP" else "file.wav"
    for start, ending in ((b"ID3", "mp3"), (b"\xff\xfb", "mp3"), (b"\xff\xf3", "mp3"), (b"OggS", "ogg"),
                          (b"fLaC", "flac"), (b"%PDF", "pdf"), (b"\x89PNG", "png"), (b"\xff\xd8", "jpg"),
                          (b"\x1aE\xdf\xa3", "webm")):
        if head.startswith(start):
            return f"file.{ending}"
    if head[4:8] == b"ftyp":
        return "file.m4a" if head[8:11] == b"M4A" else "file.mp4"
    raise NevisaError("The kind of file is not known from its bytes. Give a path, or a file object with a name.")


def _created(made: Any) -> dict[str, Any]:
    """The new job in an answer: ``created`` is a list, one job, or the answer is the job itself."""
    if isinstance(made, dict):
        if made.get("errors"):
            raise api_error(400, made["errors"][0])
        job = made.get("created", made)
        job = job[0] if isinstance(job, list) and job else job
        if isinstance(job, dict) and job.get("job_key"):
            return job
    raise ApiError("The server made no job.", body=made)


def _chat(messages: str | Sequence[dict[str, str]], max_tokens: int | None, temperature: float | None,
          options: dict[str, Any], *, stream: bool) -> dict[str, Any]:
    body: dict[str, Any] = {
        "messages": [{"role": "user", "content": messages}] if isinstance(messages, str) else list(messages),
        "stream": stream, **options,
    }
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    return body
