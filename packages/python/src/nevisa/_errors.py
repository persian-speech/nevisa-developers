from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ._results import Job


class NevisaError(Exception):
    """Every error of this library."""


class ConnectionFailed(NevisaError):
    """The server was not reached, or the connection broke."""


class ApiError(NevisaError):
    """The server refused a request. ``status`` is the HTTP status, ``code`` a short reason."""

    def __init__(self, message: str, *, status: int | None = None, code: str = "", body: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.body = body


class AuthenticationError(ApiError):
    """The API key is missing, wrong or revoked."""


class NotEnoughCredit(ApiError):
    """The account has no tokens left for this request."""


class PermissionDenied(ApiError):
    """The service is switched off, or too many of your jobs are waiting (``code``)."""


class NotFound(ApiError):
    """There is no such job in this account."""


class RateLimited(ApiError):
    """Too many requests in a minute. ``retry_after`` is the number of seconds to wait."""

    def __init__(self, message: str, *, retry_after: float | None = None, **kwargs: Any):
        super().__init__(message, **kwargs)
        self.retry_after = retry_after


class ServiceUnavailable(ApiError):
    """The server cannot answer now (5xx, maintenance). Try again later."""


class JobFailed(NevisaError):
    """A job ended without a result. ``job.status`` is failed, canceled or paused."""

    def __init__(self, job: Job):
        super().__init__(job.error or f"The job is {job.status}.")
        self.job = job


class WaitTimeout(NevisaError):
    """The job was still running when the waiting time ended. It goes on: ``job.wait()`` again."""

    def __init__(self, job: Job):
        super().__init__(f"The job {job.key} is still {job.status}. It goes on: call wait() again.")
        self.job = job


def _message(body: Any) -> tuple[str, str]:
    """(message, code) of an error answer: ours, the OpenAI shape, or fields with their problems."""
    if not isinstance(body, dict):
        return "", ""
    refused = body.get("errors")
    if isinstance(refused, list) and refused and isinstance(refused[0], dict):  # one item for a refused file
        body = refused[0]
    error = body.get("error") or body.get("detail") or ""
    code = body.get("code") or ""
    if isinstance(error, dict):
        return str(error.get("message") or ""), str(error.get("code") or code or "")
    if error:
        return str(error), str(code)
    fields = []
    for name, problems in body.items():
        if name == "code":
            continue
        problems = problems if isinstance(problems, list) else [problems]
        fields.append(f"{name}: {', '.join(str(p) for p in problems)}")
    return "; ".join(fields), str(code)


def _seconds(value: Any) -> float | None:
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        return None


CREDIT_CODES = {"insufficient_credit", "usage_exceeded", "usage_exhausted"}


def api_error(status: int | None, body: Any = None, *, text: str = "", retry_after: Any = None) -> ApiError:
    message, code = _message(body)
    message = message or text.strip()[:300] or f"HTTP {status}"
    details: dict[str, Any] = {"status": status, "code": code, "body": body}
    if status == 429 or code in ("rate_limited", "rate_limit_exceeded"):
        return RateLimited(message, retry_after=_seconds(retry_after), **details)
    if status == 402 or code in CREDIT_CODES:
        return NotEnoughCredit(message, **details)
    kind = {401: AuthenticationError, 403: PermissionDenied, 404: NotFound}.get(status or 0, ApiError)
    if status is not None and status >= 500:
        kind = ServiceUnavailable
    return kind(message, **details)
