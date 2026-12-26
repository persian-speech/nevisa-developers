"""The client against a small server that answers as the platform does."""

import contextlib
import io
import json
import os
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import nevisa
from nevisa import Nevisa, _cli

KEY = "nv_test"
os.environ["NO_PROXY"] = "*"  # a proxy of this computer must not answer for the test server


class Api(BaseHTTPRequestHandler):
    calls = []
    script = []  # answers given before the usual ones: (status, headers, body)
    states = {}

    def log_message(self, *args):
        pass

    def answer(self, status, body=b"", headers=None):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        for name, value in {"Content-Type": "application/json", **(headers or {})}.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.headers.get("Transfer-Encoding") == "chunked":
            while size := int(self.rfile.readline(), 16):
                body += self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
        Api.calls.append((self.command, self.path, body, dict(self.headers)))
        if self.headers.get("X-API-Key") != KEY:
            return self.answer(401, {"detail": "Invalid API key."})
        if Api.script:
            status, headers, answer = Api.script.pop(0)
            return self.answer(status, answer, headers)
        path = self.path.partition("?")[0]
        if self.command == "DELETE":
            return self.answer(204)
        if path == "/api/tts/jobs/models/":
            return self.answer(200, [{"id": "ariana-neda", "voices": ["karimi", "sara"]},
                                     {"id": "pocket-nova", "voices": ["a", "b", "c"]}, {"id": "clone", "voices": []}])
        if path == "/api/llm/v1/chat/completions":
            if json.loads(body)["stream"]:
                lines = [{"choices": [{"delta": {"content": "سلا"}}]}, {"choices": [{"delta": {}}]},
                         {"choices": [{"delta": {"content": "م"}}]}]
                text = "".join(f"data: {json.dumps(line)}\n\n" for line in lines) + "data: [DONE]\n\n"
                return self.answer(200, text.encode(), {"Content-Type": "text/event-stream"})
            return self.answer(200, {"choices": [{"message": {"content": "سلام"}}]})
        if self.command == "POST" and path.endswith(("/upload/", "/jobs/", "/synthesize/", "/url/")):
            job = {"job_key": "k1", "status": "pending", "progress": 0}
            if "/translate/" in path or path.endswith("/url/"):
                return self.answer(201, job)
            return self.answer(201, {"created": job if "/tts/" in path else [job], "errors": []})
        if path.endswith(("/export/", "/file/", "/audio/")):
            return self.answer(200, f"FILE {self.path}".encode(), {"Content-Type": "application/octet-stream"})
        if path.endswith("/k1/"):
            state = Api.states.get("k1") or {}
            return self.answer(200, {
                "job_key": "k1", "status": "completed", "progress": 100, "result_text": "متن",
                "source_text": "text", "duration_seconds": 3.5, "kind": "srt",
                "segments": [{"start_time": 0, "end_time": 1.5, "text": "متن", "speaker": "SPEAKER_00",
                              "words": [{"word": "متن", "start": 0.1, "end": 1.2}]}],
                "pages": [{"page_index": 3, "text": "صفحه"}], **state})
        if path.endswith("/jobs/"):
            return self.answer(200, [{"job_key": "k1", "status": "completed"}, {"job_key": "k2", "status": "failed"}])
        return self.answer(404, {"detail": "Not found."})

    do_GET = do_POST = do_DELETE = handle_any


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Api.calls, Api.script, Api.states = [], [], {}
        self.nv = Nevisa(KEY, base_url=self.base + "/")
        self.addCleanup(self.nv.close)
        sleep = mock.patch("time.sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.file = Path(self.dir.name) / "جلسه.wav"
        self.file.write_bytes(b"RIFFsound")

    def field(self, name, call=0):
        body = Api.calls[call][2].decode("utf-8", "replace")
        found = re.search(rf'name="{name}"[^\r]*\r\n(?:Content-[^\r]*\r\n)*\r\n(.*?)\r\n--', body, re.S)
        return found and found[1]

    def test_transcribe_waits_and_reads_the_result(self):
        job = self.nv.transcribe(self.file, speakers=2, words={"گویش پردازش": "گویش‌پرداز"}, english_digits=True)
        self.assertEqual((job.text, job.duration, job.status), ("متن", 3.5, "completed"))
        segment = job.segments[0]
        self.assertEqual((segment.start, segment.end, segment.speaker), (0, 1.5, "SPEAKER_00"))
        self.assertEqual(segment.words, [nevisa.Word("متن", 0.1, 1.2)])
        self.assertEqual(self.field("diarization"), "true")
        self.assertEqual((self.field("min_speakers"), self.field("max_speakers")), ("2", "2"))
        self.assertEqual(self.field("english_digits"), "true")
        self.assertEqual(self.field("word_timestamps"), "false")
        self.assertIsNone(self.field("engine"))
        self.assertEqual(json.loads(self.field("words")), [{"heard": "گویش پردازش", "write": "گویش‌پرداز"}])
        self.assertEqual(self.field("audio"), "RIFFsound")
        self.assertIn("nevisa-python/", Api.calls[0][3]["User-Agent"])

    def test_transcribe_an_address(self):
        self.nv.transcribe("https://example.com/a.mp3")
        self.assertEqual(Api.calls[0][1], "/api/jobs/url/")
        self.assertIn(b"audio_url=https%3A%2F%2Fexample.com%2Fa.mp3", Api.calls[0][2])

    def test_kinds_of_file(self):
        self.nv.transcribe(b"ID3sound", wait=False)
        self.assertIn(b'filename="file.mp3"', Api.calls[0][2])
        with self.file.open("rb") as handle:
            self.nv.transcribe(handle, wait=False)
        self.assertIn("جلسه.wav", Api.calls[1][2].decode())
        self.nv.ocr(io.BytesIO(b"%PDF-1.7"), wait=False)
        self.assertIn(b'filename="file.pdf"', Api.calls[2][2])
        with self.assertRaises(nevisa.NevisaError):
            self.nv.transcribe(b"what is this?")
        with self.assertRaises(TypeError):
            self.nv.transcribe(12)
        with self.assertRaises(FileNotFoundError):
            self.nv.transcribe("no-such-file.mp3")

    def test_save_and_export(self):
        job = self.nv.transcript("k1")
        path = job.save(Path(self.dir.name) / "a.srt")
        self.assertEqual(path.read_bytes(), b"FILE /api/jobs/k1/export/?format=srt")
        with self.assertRaises(ValueError):
            job.save("a.xyz")
        self.assertIn(b"as=srt", self.nv.translation("k1").save(Path(self.dir.name) / "b.srt").read_bytes())
        self.assertIn(b"format=md", self.nv.document("k1").export("md"))

    def test_speak(self):
        speech = self.nv.speak("سلام", voice=2)
        self.assertEqual(speech.audio(), b"FILE /api/tts/jobs/k1/audio/?format=mp3&download=1")
        self.assertIn(b"model=pocket-nova&voice=b", Api.calls[1][2])
        self.nv.speak("سلام", model="ariana-neda", voice="sara", wait=False)
        self.assertIn(b"model=ariana-neda&voice=sara", Api.calls[-1][2])
        self.nv.speak("سلام", model="clone", reference=self.file, wait=False)
        self.assertEqual(self.field("reference", -1), "RIFFsound")
        for model, voice in ((None, 9), (None, 0), ("ariana-neda", 3), ("none", 1)):
            with self.assertRaises(ValueError):
                self.nv.speak("سلام", model=model, voice=voice)

    def test_ocr_and_pages(self):
        document = self.nv.ocr(b"%PDF", pages=[1, 4])
        self.assertEqual(self.field("pages"), "1,4")
        self.assertEqual(document.pages, [nevisa.Page(4, "صفحه")])

    def test_translate(self):
        self.assertEqual(self.nv.translate("Hello", to="fa").text, "متن")
        self.assertEqual(json.loads(Api.calls[0][2])["target"], "fa")
        self.nv.translate(file=self.file, to="en", wait=False)
        self.assertEqual(self.field("target", -1), "en")
        for given in ({}, {"text": "a", "file": self.file}):
            with self.assertRaises(ValueError):
                self.nv.translate(to="fa", **given)
        self.nv.translation("k1").delete()
        self.assertEqual(Api.calls[-1][:2], ("DELETE", "/api/translate/jobs/k1/"))

    def test_chat(self):
        self.assertEqual(self.nv.chat("سلام", max_tokens=5), "سلام")
        self.assertEqual(json.loads(Api.calls[0][2]),
                         {"messages": [{"role": "user", "content": "سلام"}], "stream": False, "max_tokens": 5})
        self.assertEqual("".join(self.nv.chat_stream("سلام")), "سلام")
        Api.script = [(402, {}, {"error": {"message": "No credit", "code": "insufficient_credit"}})]
        with self.assertRaises(nevisa.NotEnoughCredit):
            list(self.nv.chat_stream("سلام"))

    def test_lists_and_delete(self):
        jobs = self.nv.transcripts()
        self.assertEqual([j.key for j in jobs], ["k1", "k2"])
        self.assertTrue(jobs[1].done)
        jobs[0].delete()
        self.assertEqual(Api.calls[-1][:2], ("DELETE", "/api/jobs/k1/delete/"))

    def test_failed_and_unfinished_jobs(self):
        Api.states = {"k1": {"status": "failed", "error_message": "Broken file."}}
        with self.assertRaisesRegex(nevisa.JobFailed, "Broken file") as caught:
            self.nv.transcribe(self.file)
        self.assertEqual(caught.exception.job.key, "k1")
        Api.states = {"k1": {"status": "processing"}}
        with self.assertRaises(nevisa.WaitTimeout) as caught:
            self.nv.transcribe(self.file, timeout=0)
        self.assertEqual(caught.exception.job.key, "k1")

    def test_refused_file(self):
        refusal = {"file": "a", "error": "Too long.", "code": "duration_exceeded"}
        Api.script = [(201, {}, {"created": [], "errors": [refusal]})]
        with self.assertRaisesRegex(nevisa.ApiError, "Too long") as caught:
            self.nv.transcribe(self.file)
        self.assertEqual(caught.exception.code, "duration_exceeded")
        Api.script = [(400, {}, {"created": [], "errors": [{**refusal, "code": "usage_exceeded"}]})]
        with self.assertRaisesRegex(nevisa.NotEnoughCredit, "Too long"):
            self.nv.transcribe(self.file)

    def test_error_kinds(self):
        for status, body, kind, text in (
            (403, {"error": "Off", "code": "section_disabled"}, nevisa.PermissionDenied, "Off"),
            (404, {"detail": "Not found."}, nevisa.NotFound, "Not found"),
            (402, {"error": "No credit", "code": "insufficient_credit"}, nevisa.NotEnoughCredit, "No credit"),
            (400, {"target": ["Choose two languages."]}, nevisa.ApiError, "target: Choose two languages."),
        ):
            Api.script = [(status, {}, body)]
            with self.assertRaisesRegex(kind, text) as caught:
                self.nv.balance()
            self.assertEqual(caught.exception.status, status)
        with self.assertRaises(nevisa.AuthenticationError):
            Nevisa("nv_wrong", base_url=self.base).balance()
        with mock.patch.dict("os.environ", {"NEVISA_API_KEY": ""}), self.assertRaises(nevisa.AuthenticationError):
            Nevisa()

    def test_waits_when_over_the_limit(self):
        limited = (429, {"Retry-After": "7"}, {"code": "rate_limited", "error": "Slow down"})
        Api.script = [limited]
        job = self.nv.transcribe(self.file, wait=False)
        self.assertEqual(job.key, "k1")
        self.sleep.assert_called_once_with(7.0)
        self.assertEqual(self.field("audio", 1), "RIFFsound")  # the whole file again
        Api.script = [limited] * 9
        with self.assertRaises(nevisa.RateLimited) as caught:
            self.nv.balance()
        self.assertEqual(caught.exception.retry_after, 7)

    def test_a_post_is_not_sent_twice(self):
        Api.script = [(503, {}, {"error": "Busy"})]
        with self.assertRaises(nevisa.ServiceUnavailable):
            self.nv.transcribe(self.file)
        self.assertEqual(len(Api.calls), 1)
        Api.script = [(503, {}, {"error": "Busy"}), (502, {"Content-Type": "text/html"}, b"<html>")]
        self.assertEqual(self.nv.transcript("k1").text, "متن")

    def test_the_key_does_not_follow_a_redirect(self):
        Api.script = [(302, {"Location": "https://elsewhere.example/"}, b"")]
        with self.assertRaisesRegex(nevisa.ApiError, "elsewhere"):
            self.nv.balance()
        self.assertEqual(len(Api.calls), 1)

    def test_no_server(self):
        with self.assertRaises(nevisa.ConnectionFailed):
            Nevisa(KEY, base_url="http://127.0.0.1:9", max_retries=1).balance()

    def cli(self, *args, key=KEY):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict("os.environ", {"NEVISA_API_KEY": key, "NEVISA_BASE_URL": self.base}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            return _cli.main(list(args)), out.getvalue().strip(), err.getvalue().strip()

    def test_command_line(self):
        self.assertEqual(self.cli("transcribe", str(self.file)), (0, "متن", ""))
        out = str(Path(self.dir.name) / "o.docx")
        self.assertEqual(self.cli("ocr", str(self.file), "-o", out)[:2], (0, out))
        self.assertEqual(self.cli("chat", "سلام")[1], "سلام")
        self.assertIn("speakers: 3", self.cli("voices")[1])
        self.assertEqual(self.cli("translate", "Hello", "--to", "fa")[1], "متن")
        code, _, err = self.cli("balance", key="nv_wrong")
        self.assertEqual((code, err), (1, "nevisa: Invalid API key."))


if __name__ == "__main__":
    unittest.main()
