from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from ._errors import JobFailed, WaitTimeout

if TYPE_CHECKING:
    from typing_extensions import Self

    from ._http import Http

RUNNING = ("pending", "processing")


@dataclass(frozen=True)
class Word:
    """A word with its time in seconds."""

    text: str
    start: float | None
    end: float | None


@dataclass(frozen=True)
class Segment:
    """A part of a recording. ``speaker`` is set with ``speakers=True``."""

    start: float | None
    end: float | None
    text: str
    speaker: str | None
    words: list[Word]


@dataclass(frozen=True)
class Page:
    """A page of a document; ``number`` starts at 1."""

    number: int
    text: str


class Job:
    """Work on the server. ``data`` is the last answer of the server, as it came."""

    _path: ClassVar[str]
    _delete_path: ClassVar[str] = "delete/"

    def __init__(self, http: Http, data: dict[str, Any]):
        self._http = http
        self.data = data

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.key} {self.status}>"

    @property
    def key(self) -> str:
        """The key of the job: keep it to come back to the job later."""
        return str(self.data["job_key"])

    @property
    def status(self) -> str:
        """pending, processing, completed, failed, canceled or paused."""
        return str(self.data["status"])

    @property
    def progress(self) -> float:
        """0 to 100."""
        return float(self.data.get("progress") or 0)

    @property
    def error(self) -> str:
        return self.data.get("error_message") or ""

    @property
    def done(self) -> bool:
        """The work ended, well or not."""
        return self.status not in RUNNING

    def refresh(self) -> Self:
        """Ask the server for the present state."""
        self.data = self._http.json("GET", self._url())
        return self

    def wait(self, timeout: float | None = None, on_progress: Callable[[Self], object] | None = None) -> Self:
        """Wait until the job is completed. Raises ``JobFailed`` or, after ``timeout`` seconds,
        ``WaitTimeout`` (the job goes on)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        pause = 1.0
        while not self.done:
            if deadline is not None and time.monotonic() + pause > deadline:
                raise WaitTimeout(self)
            time.sleep(pause)
            pause = min(5.0, pause * 1.3)
            self.refresh()
            if on_progress:
                on_progress(self)
        if self.status != "completed":
            raise JobFailed(self)
        return self

    def cancel(self) -> Self:
        """Stop the work."""
        self._http.request("POST", self._url("cancel/"))
        return self.refresh()

    def delete(self) -> None:
        """Remove the job, its file and its result from the server."""
        self._http.request("DELETE", self._url(self._delete_path))

    def _url(self, end: str = "") -> str:
        return f"{self._path}{self.key}/{end}"

    def _download(self, end: str, **params: Any) -> bytes:
        return self._http.request("GET", self._url(end), params=params).content

    def _save(self, path: str | PathLike[str], content: bytes) -> Path:
        target = Path(path)
        target.write_bytes(content)
        return target


def _format(path: str | PathLike[str], given: str | None, known: tuple[str, ...]) -> str:
    name = given or Path(path).suffix.lstrip(".").lower()
    if name not in known:
        raise ValueError(f"Unknown format {name!r}. Use one of: {', '.join(known)}.")
    return name


class Transcript(Job):
    """The text of a recording."""

    _path = "/api/jobs/"
    FORMATS = ("txt", "srt", "vtt", "docx", "json", "tsv", "word-json", "speaker-docx")

    @property
    def text(self) -> str:
        return self.data.get("result_text") or ""

    @property
    def duration(self) -> float | None:
        """Length of the recording in seconds."""
        return self.data.get("duration_seconds")

    @property
    def segments(self) -> list[Segment]:
        return [
            Segment(
                start=s.get("start_time"), end=s.get("end_time"), text=s.get("text") or "",
                speaker=s.get("speaker") or None,
                words=[Word(w.get("word") or "", w.get("start"), w.get("end")) for w in s.get("words") or []],
            )
            for s in self.data.get("segments") or []
        ]

    def export(self, format: str = "txt") -> bytes:
        """The transcript as a file: txt, srt, vtt, docx, json, tsv, word-json or speaker-docx."""
        return self._download("export/", format=_format("", format, self.FORMATS))

    def save(self, path: str | PathLike[str], format: str | None = None) -> Path:
        """Write the transcript to a file; the format is that of its name (``meeting.srt``)."""
        return self._save(path, self.export(_format(path, format, self.FORMATS)))


class Speech(Job):
    """A text read aloud."""

    _path = "/api/tts/jobs/"
    FORMATS = ("mp3", "wav")

    @property
    def duration(self) -> float | None:
        """Length of the speech in seconds."""
        return self.data.get("duration_seconds")

    def audio(self, format: str = "mp3") -> bytes:
        """The sound as mp3 or wav."""
        return self._download("audio/", format=_format("", format, self.FORMATS), download=1)

    def save(self, path: str | PathLike[str], format: str | None = None) -> Path:
        """Write the sound to a file ending in .mp3 or .wav."""
        return self._save(path, self.audio(_format(path, format, self.FORMATS)))


class Document(Job):
    """The text of a picture or a PDF."""

    _path = "/api/ocr/jobs/"
    FORMATS = ("txt", "md", "docx", "json")

    @property
    def text(self) -> str:
        return self.data.get("result_text") or ""

    @property
    def pages(self) -> list[Page]:
        return [
            Page(number=int(page.get("page_index") or 0) + 1, text=page.get("text") or "")
            for page in self.data.get("pages") or []
        ]

    def export(self, format: str = "txt") -> bytes:
        """The text as a file: txt, md, docx or json."""
        return self._download("export/", format=_format("", format, self.FORMATS))

    def save(self, path: str | PathLike[str], format: str | None = None) -> Path:
        """Write the text to a file; the format is that of its name (``scan.docx``)."""
        return self._save(path, self.export(_format(path, format, self.FORMATS)))


class Translation(Job):
    """A translated text or document."""

    _path = "/api/translate/jobs/"
    _delete_path = ""

    @property
    def text(self) -> str:
        return self.data.get("result_text") or ""

    @property
    def source_text(self) -> str:
        return self.data.get("source_text") or ""

    def export(self, format: str = "docx") -> bytes:
        """The translation as txt or docx, or as the subtitle format (srt, vtt) that was sent."""
        own = self.data.get("kind")
        known = ("txt", "docx", own) if own in ("srt", "vtt") else ("txt", "docx")
        return self._download("file/", **{"as": _format("", format, known)})

    def save(self, path: str | PathLike[str], format: str | None = None) -> Path:
        """Write the translation to a file; the format is that of its name."""
        return self._save(path, self.export(format or Path(path).suffix.lstrip(".").lower()))
