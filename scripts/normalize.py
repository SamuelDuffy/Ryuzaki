"""Normalize raw exports into model-ready JSON Lines (one message per line).

    uv run python scripts/normalize.py INPUT [INPUT ...] --out case/messages.jsonl
        [--format FORMAT]   # whatsapp_txt slack_export discord_json telegram_json email
                            # mapped txt_chat json_chat
        [--mapping '{"speaker": "from.name", "text": "body", "timestamp": "ts"}']

Each input is auto-detected unless --format is given (a Slack export is a directory; email
can be several .eml files or an .mbox). Output records:
    {"source_id", "index", "speaker", "text", "timestamp_utc", "conversation_id", "format"}
The summary printed at the end lists speakers with message and word counts only, never text.
The output file contains message text: keep it under data/ or a case folder, never commit it.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from textstyle_core.ingest import ParseError, ParseResult, parse
from textstyle_core.ingest.importers import (
    detect_format,
    import_discord,
    import_email,
    import_mapped,
    import_slack,
    import_telegram,
    import_whatsapp,
)


def _load(path: Path, fmt: str, mapping: dict[str, str] | None) -> tuple[str, ParseResult]:
    sid = path.name
    if fmt == "slack_export":
        return fmt, import_slack(path, source_id=sid)
    if fmt == "email":
        files = (
            sorted(path.glob("*.eml")) + sorted(path.glob("*.mbox")) if path.is_dir() else [path]
        )
        return fmt, import_email(files, source_id=sid)
    text = path.read_text(encoding="utf-8", errors="replace")
    if fmt == "whatsapp_txt":
        return fmt, import_whatsapp(text, source_id=sid)
    if fmt == "discord_json":
        return fmt, import_discord(text, source_id=sid)
    if fmt == "telegram_json":
        return fmt, import_telegram(text, source_id=sid)
    if fmt == "mapped":
        if mapping is None:
            raise ParseError("--format mapped needs --mapping")
        return fmt, import_mapped(text, mapping, source_id=sid)
    if fmt in ("txt_chat", "json_chat"):
        return fmt, parse(text, fmt, source_id=sid)  # type: ignore[arg-type]
    raise ParseError(f"unknown format {fmt!r}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--format", default=None)
    ap.add_argument("--mapping", default=None, help="JSON object of field paths (format 'mapped')")
    ap.add_argument(
        "--api-json",
        type=Path,
        default=None,
        help="also write one API-ready chat JSON array (speaker, content, timestamp, "
        "conversation_id) merging all inputs, e.g. every channel of a Discord server",
    )
    a = ap.parse_args()
    mapping = json.loads(a.mapping) if a.mapping else None
    a.out.parent.mkdir(parents=True, exist_ok=True)
    speakers: Counter[str] = Counter()
    api_rows: list[dict[str, object]] = []
    words: Counter[str] = Counter()
    n_skipped = 0
    with a.out.open("w", encoding="utf-8") as f:
        for path in a.inputs:
            fmt = a.format or ("mapped" if mapping else detect_format(path))
            if fmt is None:
                sys.exit(f"{path}: could not detect the format; pass --format (or --mapping)")
            try:
                fmt, res = _load(path, fmt, mapping)
            except ParseError as exc:
                sys.exit(f"{path}: {exc}")
            n_skipped += res.n_unparsed_lines
            for m in res.messages:
                f.write(
                    json.dumps(
                        {
                            "source_id": res.source_id,
                            "index": m.index,
                            "speaker": m.speaker,
                            "text": m.text,
                            "timestamp_utc": m.timestamp_utc.isoformat()
                            if m.timestamp_utc
                            else None,
                            "conversation_id": m.conversation_id,
                            "source_message_id": m.source_message_id,
                            "reply_to": m.reply_to,
                            "format": fmt,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
                api_rows.append(
                    {
                        "speaker": m.speaker,
                        "content": m.text,
                        "timestamp": m.timestamp_utc.isoformat() if m.timestamp_utc else None,
                        "conversation_id": f"{res.source_id}:{m.conversation_id}"
                        if m.conversation_id
                        else res.source_id,
                    }
                )
                speakers[m.speaker] += 1
                words[m.speaker] += len(m.text.split())
            print(
                f"{path}: {fmt}, {len(res.messages)} messages, "
                f"{res.n_unparsed_lines} skipped lines/items"
            )
    print(f"\nwrote {sum(speakers.values())} messages to {a.out} ({n_skipped} skipped)")
    if a.api_json:
        a.api_json.parent.mkdir(parents=True, exist_ok=True)
        a.api_json.write_text(json.dumps(api_rows, ensure_ascii=False), encoding="utf-8")
        print(f"wrote API chat JSON ({len(api_rows)} messages) to {a.api_json}")
    print(f"{'speaker':40} {'messages':>8} {'words':>8}")
    for s, n in speakers.most_common():
        print(f"{s[:40]:40} {n:>8} {words[s]:>8}")


if __name__ == "__main__":
    main()
