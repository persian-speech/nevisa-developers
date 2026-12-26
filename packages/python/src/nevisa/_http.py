from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from ._errors import ApiError, ConnectionFailed, RateLimited, api_error
from ._version import __version__

RETRY_READS = {502, 503, 504}
LONGEST_WAIT = 65.0


class Http:
    """Requests with the key, clear errors and safe retries."""

    def __init__(self, api_key: str, base_url: str, timeout: float, max_retries: int,
                 transport: httpx.BaseTransport | None = None):
        self.base_url = base_url
        self.max_retries = max_retries
        self.auth = {"X-API-Key": api_key}
        self.user_agent = f"nevisa-python/{__version__}"
        # Redirects are not followed: the key must not go to another address.
        self.client = httpx.Client(
            base_url=base_url, headers={**self.auth, "User-Agent": self.user_agent}, follow_redirects=False,
            timeout=httpx.Timeout(timeout, connect=15.0), transport=transport,
        )

    def close(self) -> None:
        self.client.close()

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        attempt = 0
        while True:
            try:
                return self._once(method, path, **kwargs)
            except (ApiError, ConnectionFailed) as exc:
                wait = self._retry_wait(method, exc, attempt)
                if wait is None:
                    raise
            attempt += 1
            time.sleep(wait)

    def json(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self.request(method, path, **kwargs)
        try:
            return response.json()
        except ValueError as exc:
            raise ApiError("The answer is not JSON. Is the address right?", status=response.status_code,
                           body=response.text[:300]) from exc

    @contextmanager
    def stream(self, method: str, path: str, **kwargs: Any) -> Iterator[httpx.Response]:
        try:
            with self.client.stream(method, path, **kwargs) as response:
                if not response.is_success:
                    response.read()
                    raise _error(response)
                yield response
        except httpx.TransportError as exc:
            raise ConnectionFailed(str(exc) or type(exc).__name__) from exc

    def _once(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self.client.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise ConnectionFailed(str(exc) or type(exc).__name__) from exc
        if not response.is_success:
            raise _error(response)
        return response

    def _retry_wait(self, method: str, exc: Exception, attempt: int) -> float | None:
        """Seconds to wait before another try; None to give up.

        A request over the limit was not processed and one that found no server did not arrive,
        so both are safe to repeat. Any other failed POST may have been accepted: it is not
        sent twice, as it could be charged twice.
        """
        if attempt >= self.max_retries:
            return None
        backoff = min(8.0, 0.5 * 2**attempt)
        if isinstance(exc, RateLimited):
            wait = exc.retry_after if exc.retry_after is not None else backoff
            return wait if wait <= LONGEST_WAIT else None
        if isinstance(exc, ConnectionFailed):
            arrived = not isinstance(exc.__cause__, (httpx.ConnectError, httpx.ConnectTimeout))
            return backoff if method == "GET" or not arrived else None
        if method == "GET" and isinstance(exc, ApiError) and exc.status in RETRY_READS:
            return backoff
        return None


def _error(response: httpx.Response) -> ApiError:
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.is_redirect:
        return ApiError(f"The server moved to {response.headers.get('Location', '?')}. Check base_url.",
                        status=response.status_code)
    text = "" if response.headers.get("content-type", "").startswith("text/html") else response.text
    return api_error(response.status_code, body, text=text, retry_after=response.headers.get("Retry-After"))
