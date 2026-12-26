"""Nevisa: Persian speech to text, text to speech, OCR and translation.

    from nevisa import Nevisa

    nv = Nevisa()  # reads NEVISA_API_KEY
    print(nv.transcribe("meeting.mp3").text)
"""

from ._client import Nevisa
from ._errors import (
    ApiError,
    AuthenticationError,
    ConnectionFailed,
    JobFailed,
    NevisaError,
    NotEnoughCredit,
    NotFound,
    PermissionDenied,
    RateLimited,
    ServiceUnavailable,
    WaitTimeout,
)
from ._live import LiveEvent
from ._results import Document, Job, Page, Segment, Speech, Transcript, Translation, Word
from ._version import __version__

__all__ = [
    "ApiError",
    "AuthenticationError",
    "ConnectionFailed",
    "Document",
    "Job",
    "JobFailed",
    "LiveEvent",
    "Nevisa",
    "NevisaError",
    "NotEnoughCredit",
    "NotFound",
    "Page",
    "PermissionDenied",
    "RateLimited",
    "Segment",
    "ServiceUnavailable",
    "Speech",
    "Transcript",
    "Translation",
    "WaitTimeout",
    "Word",
    "__version__",
]
