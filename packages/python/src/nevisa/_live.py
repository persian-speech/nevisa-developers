from __future__ import annotations

import contextlib
import json
import threading
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from ._errors import ConnectionFailed, NevisaError, api_error

#: How far the sound may run ahead of real time: the server reads it as it is spoken.
LEAD_SECONDS = 2.0


@dataclass(frozen=True)
class LiveEvent:
    """What the server heard.

    ``partial``: the text of the phrase so far; it replaces the last partial with the same
    ``utterance``. ``final``: the phrase is finished and this text stays.
    """

    type: str
    text: str
    utterance: int
    start: float | None = None
    end: float | None = None

    @property
    def is_final(self) -> bool:
        return self.type == "final"


def stream(url: str, headers: dict[str, str], user_agent: str, start: dict[str, Any], chunks: Iterable[bytes],
           patience: float = 60.0) -> Iterator[LiveEvent]:
    from websockets.exceptions import ConnectionClosed, InvalidStatus, WebSocketException
    from websockets.sync.client import connect

    try:
        # Before websockets 16 connect() opens the connection, since then entering it does.
        connection = connect(url, additional_headers=headers, user_agent_header=user_agent, open_timeout=20,
                             close_timeout=5, max_size=None)
        socket = connection.__enter__()
    except InvalidStatus as exc:
        raise api_error(exc.response.status_code, None, text="The live service refused the connection.") from exc
    except (OSError, TimeoutError, WebSocketException) as exc:
        raise ConnectionFailed(str(exc) or type(exc).__name__) from exc

    stop = threading.Event()
    trouble: list[BaseException] = []
    sender: threading.Thread | None = None

    def send() -> None:
        sent, began = 0.0, time.monotonic()
        try:
            for chunk in chunks:
                if stop.is_set():
                    return
                # A frame of the server holds at most 1 MiB.
                for offset in range(0, len(chunk), 32_000):
                    piece = bytes(chunk[offset:offset + 32_000])
                    socket.send(piece)
                    sent += len(piece) / 2 / start["sample_rate"]
                    ahead = sent - (time.monotonic() - began) - LEAD_SECONDS
                    if ahead > 0 and stop.wait(ahead):
                        return
            socket.send(json.dumps({"type": "stop"}))
        except ConnectionClosed:
            pass  # the reader reports it
        except BaseException as exc:
            trouble.append(exc)
            socket.close()

    try:
        with contextlib.suppress(ConnectionClosed):  # refused already: the reason is waiting to be read
            socket.send(json.dumps(start))
        while True:
            try:
                message = json.loads(socket.recv(timeout=patience if sender is None else None))
            except TimeoutError as exc:
                raise ConnectionFailed("The live service does not answer.") from exc
            kind = message.get("type")
            if kind == "started" and sender is None:
                sender = threading.Thread(target=send, name="nevisa-live", daemon=True)
                sender.start()
            elif kind in ("partial", "final"):
                segment = message.get("segment") or {}
                yield LiveEvent(kind, message.get("text") or "", int(message.get("utterance") or 0),
                                segment.get("start_time"), segment.get("end_time"))
            elif kind == "done":
                return
            elif kind == "usage_exhausted":
                raise api_error(402, {"error": message.get("detail"), "code": "usage_exhausted"})
            elif kind == "site_unavailable":
                raise api_error(503, {"error": message.get("error") or message.get("detail"),
                                      "code": message.get("code") or kind})
            elif kind == "error":
                status = 429 if message.get("code") == "rate_limited" else None
                raise api_error(status, {"error": message.get("detail"), "code": message.get("code")},
                                retry_after=message.get("retry_after"))
    except ConnectionClosed as exc:
        if trouble:
            raise trouble[0] from None
        code = exc.rcvd.code if exc.rcvd else None
        if code in (4401, 4403, 4429):
            text = {4401: "The API key is not valid.", 4403: "The live service is switched off.",
                    4429: "Too many live sessions in a minute."}[code]
            raise api_error(code - 4000, None, text=text) from exc
        raise ConnectionFailed("The live connection was closed.") from exc
    finally:
        stop.set()
        connection.__exit__(None, None, None)
        if sender is not None:
            sender.join(timeout=1)


def microphone(sample_rate: int, device: int | str | None = None) -> Iterator[bytes]:
    """Sound of the microphone, 100 ms at a time."""
    try:
        import sounddevice
    except (ImportError, OSError) as exc:
        raise NevisaError("The microphone needs one more package: pip install 'nevisa[mic]'") from exc
    with sounddevice.RawInputStream(samplerate=sample_rate, channels=1, dtype="int16", device=device,
                                    blocksize=sample_rate // 10) as source:
        while True:
            data, _ = source.read(sample_rate // 10)
            yield bytes(data)
