#!/usr/bin/env python3
"""A deterministic fake of whisper.cpp's `whisper-cli`, for tests and e2e only. Runs no model.

It takes the arguments the ASR adapter passes (`-m MODEL -f WAV -l LANG -nf -np -oj -of PREFIX`)
and writes `PREFIX.json` in whisper.cpp's `-oj` shape. The "transcript" is scripted inside the
synthetic fixture itself: a RIFF chunk `ryfk` holding JSON

    {"language": "es", "segments": [[from_ms, to_ms, "text"], ...]}

A WAV without that chunk gives no segments and language "en". The model file must exist (the
adapter passes the verified weights path). Standard library only, so any python3 runs it.
Exit status 2 on bad arguments or an unreadable input, like a real CLI.
"""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path


def _script(data: bytes) -> dict[str, object]:
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV")
    at = 12
    while at + 8 <= len(data):
        cid = data[at : at + 4]
        (size,) = struct.unpack("<I", data[at + 4 : at + 8])
        body = data[at + 8 : at + 8 + size]
        if cid == b"ryfk":
            got = json.loads(body.decode("utf-8"))
            assert isinstance(got, dict)
            return got
        at += 8 + size + (size % 2)
    return {"language": "en", "segments": []}


def main(argv: list[str]) -> int:
    opts: dict[str, str] = {}
    flags = {"-nf", "-np", "-oj"}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in flags:
            opts[a] = ""
            i += 1
        elif a in ("-m", "-f", "-l", "-of") and i + 1 < len(argv):
            opts[a] = argv[i + 1]
            i += 2
        else:
            return 2
    if not {"-m", "-f", "-of", "-oj"} <= set(opts) or not Path(opts["-m"]).is_file():
        return 2
    try:
        script = _script(Path(opts["-f"]).read_bytes())
    except (OSError, ValueError, AssertionError):
        return 2
    lang = opts.get("-l", "auto")
    language = script.get("language") if lang == "auto" else lang
    segs = script.get("segments") or []
    assert isinstance(segs, list)
    doc = {
        "systeminfo": "fake",
        "model": {"type": "fake"},
        "params": {"model": opts["-m"], "language": lang, "translate": False},
        "result": {"language": language},
        "transcription": [
            {"offsets": {"from": int(a), "to": int(b)}, "text": f" {t}"} for a, b, t in segs
        ],
    }
    Path(opts["-of"] + ".json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
