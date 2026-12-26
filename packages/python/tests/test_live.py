import contextlib
import json
import os
import threading
import unittest

from websockets.exceptions import ConnectionClosed
from websockets.sync.server import serve

import nevisa
from nevisa import Nevisa

os.environ["NO_PROXY"] = "*"  # a proxy of this computer must not answer for the test server


class LiveTest(unittest.TestCase):
    def setUp(self):
        self.seen = {"audio": b"", "path": "", "start": None, "key": None}
        self.mode = "ok"

        def talk(socket):
            self.seen["path"], self.seen["key"] = socket.request.path, socket.request.headers.get("X-API-Key")
            if self.mode in ("key", "limit"):
                if self.mode == "limit":
                    refusal = {"type": "error", "code": "rate_limited", "detail": "Slow", "retry_after": 9}
                    socket.send(json.dumps(refusal))
                return socket.close(4401 if self.mode == "key" else 4429)
            self.seen["start"] = json.loads(socket.recv())
            socket.send(json.dumps({"type": "started"}))
            for message in socket:
                if isinstance(message, bytes):
                    self.seen["audio"] += message
                    if self.mode == "talkative":
                        socket.send(json.dumps({"type": "partial", "text": "سل", "utterance": 0}))
                    if self.mode == "credit":
                        socket.send(json.dumps({"type": "usage_exhausted", "detail": "No time is left."}))
                    continue
                socket.send(json.dumps({"type": "partial", "text": "سل", "utterance": 0}))
                socket.send(json.dumps({"type": "final", "text": "سلام", "utterance": 0,
                                        "segment": {"start_time": 0.2, "end_time": 1.0}}))
                socket.send(json.dumps({"type": "done", "text": "سلام"}))

        def quiet(socket):
            with contextlib.suppress(ConnectionClosed):
                talk(socket)

        self.server = serve(quiet, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.nv = Nevisa("nv_test", base_url=f"http://127.0.0.1:{self.server.socket.getsockname()[1]}")
        self.addCleanup(self.nv.close)

    def test_stream(self):
        sound = [b"\1\0" * 1600, b"\2\0" * 40_000]
        events = list(self.nv.transcribe_stream(sound, fusion=True, sample_rate=48000, silence_seconds=1))
        self.assertEqual([(e.type, e.text) for e in events], [("partial", "سل"), ("final", "سلام")])
        self.assertEqual((events[1].is_final, events[1].start, events[1].end), (True, 0.2, 1.0))
        self.assertEqual(self.seen["audio"], b"".join(sound))
        self.assertEqual((self.seen["path"], self.seen["key"]), ("/api/live/v1/stream", "nv_test"))
        self.assertEqual(self.seen["start"], {"type": "start", "language": "fa", "sample_rate": 48000, "fusion": True,
                                              "silence_seconds": 1})

    def test_refusals(self):
        for mode, kind in (("key", nevisa.AuthenticationError), ("limit", nevisa.RateLimited),
                           ("credit", nevisa.NotEnoughCredit)):
            self.mode = mode
            with self.assertRaises(kind) as caught:
                list(self.nv.transcribe_stream([b"\0\0" * 800] * 3))
            if mode == "limit":
                self.assertEqual(caught.exception.retry_after, 9)

    def test_an_error_of_the_source_is_raised(self):
        def broken():
            yield b"\0\0" * 800
            raise RuntimeError("microphone gone")

        with self.assertRaisesRegex(RuntimeError, "microphone gone"):
            list(self.nv.transcribe_stream(broken()))

    def test_leaving_the_loop_closes(self):
        def endless():
            while True:
                yield b"\0\0" * 1600

        self.mode = "talkative"
        stream = self.nv.transcribe_stream(endless())
        self.assertEqual(next(stream).text, "سل")
        stream.close()
        for thread in threading.enumerate():
            if thread.name == "nevisa-live":
                thread.join(timeout=5)
                self.assertFalse(thread.is_alive())


if __name__ == "__main__":
    unittest.main()
