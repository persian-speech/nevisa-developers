"""nevisa transcribe meeting.mp3 -o meeting.srt"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

from . import Nevisa, NevisaError, __version__
from ._results import Document, Transcript, Translation


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nevisa", description="Persian speech, text and documents. The key is read from NEVISA_API_KEY.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")

    def command(name: str, text: str, out: str = "") -> argparse.ArgumentParser:
        sub = commands.add_parser(name, help=text, description=text)
        if out:
            sub.add_argument("-o", "--output", help=out)
        return sub

    sub = command("transcribe", "The text of a recording", "file to write: .txt .srt .vtt .docx .json .tsv")
    sub.add_argument("audio", help="file or web address")
    sub.add_argument("--language", default="fa")
    sub.add_argument("--engine", choices=["nevisa-file", "nevisa-live", "nevisa-fusion"])
    sub.add_argument("--speakers", action="store_true", help="tell the speakers apart")

    sub = command("listen", "Live text of the microphone (needs nevisa[mic])")
    sub.add_argument("--language", default="fa")

    sub = command("speak", "Read a text aloud")
    sub.add_argument("text")
    sub.add_argument("-o", "--output", default="speech.mp3", help="file to write: .mp3 or .wav (speech.mp3)")
    sub.add_argument("--model", help="see: nevisa voices")
    sub.add_argument("--voice", type=int, help="number of the speaker, from 1")

    sub = command("ocr", "The text of a picture or a PDF", "file to write: .txt .md .docx .json")
    sub.add_argument("document")
    sub.add_argument("--pages", help="of a PDF: 1-3 or 1,4")

    sub = command("translate", "Translate a text or a file", "file to write: .txt .docx, or the subtitle format sent")
    sub.add_argument("text", help="a text, or a file (txt, md, docx, pdf, srt, vtt)")
    sub.add_argument("--to", required=True, help="language code: fa, en, ar, ...")

    sub = command("chat", "Ask the language model")
    sub.add_argument("question")

    command("voices", "The voice models and how many speakers they have")
    command("balance", "The credit left")
    return parser


def _give(result: Transcript | Document | Translation, output: str | None) -> None:
    print(result.save(output) if output else result.text)


def _run(nv: Nevisa, args: argparse.Namespace) -> None:
    if args.command == "transcribe":
        job = nv.transcribe(args.audio, language=args.language, engine=args.engine, speakers=args.speakers)
        _give(job, args.output)
    elif args.command == "listen":
        for event in nv.listen(language=args.language):
            if event.is_final and event.text:
                print(event.text, flush=True)
    elif args.command == "speak":
        print(nv.speak(args.text, model=args.model, voice=args.voice).save(args.output))
    elif args.command == "ocr":
        _give(nv.ocr(args.document, pages=args.pages), args.output)
    elif args.command == "translate":
        given = {"file": args.text} if _is_file(args.text) else {"text": args.text}
        _give(nv.translate(**given, to=args.to), args.output)
    elif args.command == "chat":
        for piece in nv.chat_stream(args.question):
            print(piece, end="", flush=True)
        print()
    elif args.command == "voices":
        for model in nv.voices():
            print(f"{model['id']}  {model.get('label') or ''}  speakers: {len(model.get('voices') or [])}")
    elif args.command == "balance":
        print(json.dumps(nv.balance(), ensure_ascii=False, indent=2))


def _is_file(text: str) -> bool:
    try:
        return len(text) < 1000 and Path(text).is_file()
    except (OSError, ValueError):
        return False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Persian on a Windows console
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    args = _parser().parse_args(argv)
    try:
        with Nevisa() as nv:
            _run(nv, args)
    except KeyboardInterrupt:
        return 130
    except (NevisaError, ValueError, OSError) as exc:
        print(f"nevisa: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
