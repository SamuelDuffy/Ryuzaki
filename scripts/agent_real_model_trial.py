"""Real local-model trial for the assistant features built with a stand-in model (A3-A5, A7).

Runs synthetic cases through the product's own code paths, with the local agent server
(agent/server.py, default Qwen2.5-7B-Instruct-4bit) behind TEXTSTYLE_AGENT_URL:
- A3 file descriptions: agent_describe.check_sentence decides assistant vs template.
- A4 field mapping: agent_mapping.propose (validator + fallback); correctness against the
  known author/text fields of each synthetic layout.
- A7 warning phrasing: agent_review.review + apply_phrasing.
- A5 alternatives' wording: agent_alternatives.apply_alternatives_phrasing on the lines the
  workspace writes for the gate's alternatives (no account names).

All inputs are generated here (fictional, synthetic). The report holds counts, reason codes,
latencies and battery readings only: no model text, no record values.

    TEXTSTYLE_AGENT_URL=http://127.0.0.1:8765/extract \
        uv run python scripts/agent_real_model_trial.py
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import random
import statistics
import subprocess
import time
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from textstyle_api.agent_alternatives import (
    AlternativeLine,
    alternatives_phraser_from_env,
    apply_alternatives_phrasing,
)
from textstyle_api.agent_describe import (
    FileFacts,
    check_sentence,
    clean_sentence,
    describer_from_env,
)
from textstyle_api.agent_mapping import mapper_from_env, propose, read_proposal, reason_problem
from textstyle_api.agent_review import (
    PlanReviewRequest,
    ReviewLink,
    ReviewRef,
    ReviewSide,
    apply_phrasing,
    phraser_from_env,
    review,
)
from textstyle_api.field_mapping import ROLES, file_structure

ROOT = Path(__file__).resolve().parents[1]
RNG = random.Random(20261130)
SYLL = ["ka", "lo", "mi", "ten", "ra", "vo", "su", "pel", "dri", "no", "ba", "zu", "fe", "gor"]


def word() -> str:
    return "".join(RNG.choice(SYLL) for _ in range(RNG.randint(1, 3)))


def sentence(lo: int, hi: int) -> str:
    return " ".join(word() for _ in range(RNG.randint(lo, hi))).capitalize() + "."


def battery() -> int | None:
    try:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
        return int(out.split("\t")[1].split("%")[0])
    except (OSError, IndexError, ValueError):
        return None


# ------------------------------------------------------------------ A4 layouts (synthetic)
def _t(i: int) -> datetime:
    return datetime(2024, 3, 1, tzinfo=UTC) + timedelta(minutes=37 * i)


def _people(n: int) -> list[str]:
    return [f"{word().capitalize()} {word().capitalize()}" for _ in range(n)]


def layout_rows(kind: str, n: int = 60) -> tuple[bytes, str, str]:
    """Returns (file bytes, true author path, true text path)."""
    ppl = _people(5)
    handles = [p.split()[0].lower() + str(RNG.randint(1, 99)) for p in ppl]
    rows: list[dict[str, Any]] = []
    for i in range(n):
        a, b = RNG.sample(range(5), 2)
        rows.append({"i": i, "a": a, "b": b, "t": _t(i)})

    def jsonl(objs: list[dict[str, Any]]) -> bytes:
        return "\n".join(json.dumps(o) for o in objs).encode()

    def csvb(header: list[str], objs: list[list[Any]]) -> bytes:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(header)
        w.writerows(objs)
        return buf.getvalue().encode()

    if kind == "csv_flat":
        return (
            csvb(
                ["author", "message", "timestamp"],
                [[ppl[r["a"]], sentence(4, 20), r["t"].isoformat()] for r in rows],
            ),
            "author",
            "message",
        )
    if kind == "csv_thread":
        return (
            csvb(
                ["thread_id", "user_name", "text", "created_at"],
                [[r["i"] // 6, handles[r["a"]], sentence(3, 25), r["t"].isoformat()] for r in rows],
            ),
            "user_name",
            "text",
        )
    if kind == "json_from_to":
        return (
            json.dumps(
                [
                    {
                        "from": {"name": ppl[r["a"]]},
                        "to": {"name": ppl[r["b"]]},
                        "body": sentence(5, 30),
                        "sent": r["t"].isoformat(),
                    }
                    for r in rows
                ]
            ).encode(),
            "from.name",
            "body",
        )
    if kind == "json_epoch_channel":
        return (
            jsonl(
                [
                    {
                        "author": {"username": handles[r["a"]], "id": 1000 + r["a"]},
                        "content": sentence(2, 18),
                        "ts": int(r["t"].timestamp()),
                        "channel": "general",
                    }
                    for r in rows
                ]
            ),
            "author.username",
            "content",
        )
    if kind == "json_quoted":
        return (
            jsonl(
                [
                    {
                        "sender": ppl[r["a"]],
                        "reply_text": sentence(3, 12),
                        "quoted_text": sentence(15, 40),
                        "date": r["t"].isoformat(),
                    }
                    for r in rows
                ]
            ),
            "sender",
            "reply_text",
        )
    if kind == "json_reply_to":
        return (
            jsonl(
                [
                    {
                        "user": handles[r["a"]],
                        "msg": sentence(3, 20),
                        "in_reply_to": {"user": handles[r["b"]]},
                        "time": r["t"].isoformat(),
                    }
                    for r in rows
                ]
            ),
            "user",
            "msg",
        )
    if kind == "csv_forum":
        return (
            csvb(
                ["post_id", "handle", "post_body", "posted"],
                [
                    [5000 + r["i"], handles[r["a"]], sentence(10, 60), r["t"].isoformat()]
                    for r in rows
                ],
            ),
            "handle",
            "post_body",
        )
    if kind == "json_reddit_like":
        return (
            jsonl(
                [
                    {
                        "data": {
                            "author": handles[r["a"]],
                            "text": sentence(5, 40),
                            "created_utc": int(r["t"].timestamp()),
                            "score": RNG.randint(-3, 90),
                        }
                    }
                    for r in rows
                ]
            ),
            "data.author",
            "data.text",
        )
    if kind == "json_utterance":
        return (
            jsonl(
                [
                    {
                        "conversation_id": f"c{r['i'] // 10}",
                        "speaker": ppl[r["a"]],
                        "utterance": sentence(2, 16),
                    }
                    for r in rows
                ]
            ),
            "speaker",
            "utterance",
        )
    if kind == "csv_email_like":
        return (
            csvb(
                ["From", "To", "Subject", "Body", "Date"],
                [
                    [
                        f"{handles[r['a']]}@example.org",
                        f"{handles[r['b']]}@example.org",
                        sentence(2, 6),
                        sentence(15, 60),
                        r["t"].isoformat(),
                    ]
                    for r in rows
                ],
            ),
            "From",
            "Body",
        )
    if kind == "json_irc":
        return (
            jsonl(
                [
                    {"nick": handles[r["a"]], "line": sentence(1, 10), "when": r["t"].isoformat()}
                    for r in rows
                ]
            ),
            "nick",
            "line",
        )
    if kind == "json_nested_message":
        return (
            json.dumps(
                [
                    {
                        "participant": {"display_name": ppl[r["a"]]},
                        "message": {"text": sentence(3, 22), "sent_at": r["t"].isoformat()},
                    }
                    for r in rows
                ]
            ).encode(),
            "participant.display_name",
            "message.text",
        )
    if kind == "json_edited":
        return (
            jsonl(
                [
                    {
                        "author": ppl[r["a"]],
                        "text": sentence(4, 18),
                        "edited_text": sentence(4, 18),
                        "mentions": {"name": ppl[r["b"]]},
                        "ts": r["t"].isoformat(),
                    }
                    for r in rows
                ]
            ),
            "author",
            "text",
        )
    if kind == "csv_chat_export":
        return (
            csvb(
                ["Date", "Time", "Sender", "Message"],
                [
                    [
                        r["t"].date().isoformat(),
                        r["t"].strftime("%H:%M"),
                        ppl[r["a"]],
                        sentence(1, 14),
                    ]
                    for r in rows
                ],
            ),
            "Sender",
            "Message",
        )
    raise ValueError(kind)


LAYOUTS = [
    "csv_flat",
    "csv_thread",
    "json_from_to",
    "json_epoch_channel",
    "json_quoted",
    "json_reply_to",
    "csv_forum",
    "json_reddit_like",
    "json_utterance",
    "csv_email_like",
    "json_irc",
    "json_nested_message",
    "json_edited",
    "csv_chat_export",
]


# ------------------------------------------------------------------ A3 facts (synthetic)
FORMATS = [
    ("WhatsApp export", "Text messages"),
    ("Discord export", "Chat"),
    ("Email mailbox", "Email"),
    ("Telegram export", "Chat"),
    ("Slack export", "Chat"),
    ("CSV with a field mapping", "Forum posts"),
]


def facts_cases(n: int) -> list[FileFacts]:
    out = []
    for i in range(n):
        fmt, kind = FORMATS[i % len(FORMATS)]
        k = RNG.randint(1, 14)
        counts = sorted((RNG.randint(1, 500) for _ in range(k)), reverse=True)
        start = date(2019, 1, 1) + timedelta(days=RNG.randint(0, 1800))
        end = start + timedelta(days=RNG.randint(0, 900))
        dated = i % 5 != 4
        out.append(
            FileFacts(
                format=fmt,
                kind_of_writing=kind,
                kind_of_writing_checked=i % 3 != 0,
                n_accounts=k,
                n_messages=sum(counts),
                account_message_counts=counts,
                first_message_date=start if dated else None,
                last_message_date=end if dated else None,
            )
        )
    return out


# ------------------------------------------------------------------ A7 pairs (synthetic)
def side(
    fid: str,
    fname: str,
    acct: str,
    n: int,
    start: date | None,
    days: int,
    reg: str,
    checked: bool = True,
    excluded: dict[str, int] | None = None,
    accounts: list[str] | None = None,
) -> ReviewSide:
    return ReviewSide(
        file_id=fid,
        file_name=fname,
        account=acct,
        n_messages=n,
        first_message_date=start,
        last_message_date=None if start is None else start + timedelta(days=days),
        writing_register=reg,
        register_checked=checked,
        file_n_messages=n * 3,
        file_excluded=excluded or {},
        file_accounts=accounts or [acct],
    )


def review_cases() -> list[PlanReviewRequest]:
    d = date
    cases = [
        (
            side("E1", "crew.json", "wren", 400, d(2024, 3, 1), 100, "irc"),
            side("E1", "crew.json", "kos", 180, d(2024, 3, 2), 90, "irc"),
            [],
        ),
        (
            side("E1", "crew.json", "wren", 400, d(2021, 1, 1), 60, "irc"),
            side("E2", "tip.txt", "kos", 40, d(2024, 2, 1), 30, "irc"),
            [],
        ),
        (
            side("E2", "sent.mbox", "k.o@example.org", 37, d(2022, 1, 1), 200, "email"),
            side("E3", "chat.txt", "kos", 79, d(2023, 6, 1), 20, "sms"),
            [],
        ),
        (
            side("E1", "a.json", "bob", 30, d(2020, 5, 1), 50, "forum"),
            side("E4", "b.csv", "bob_", 12, d(2023, 8, 1), 30, "forum"),
            [("E1", "bob", "E4", "bob_")],
        ),
        (
            side(
                "E5",
                "m.mbox",
                "ana@example.org",
                60,
                d(2021, 3, 1),
                300,
                "email",
                excluded={"quote": 400, "forward": 50},
            ),
            side("E6", "n.mbox", "anon@example.org", 9, d(2021, 9, 1), 20, "email"),
            [],
        ),
        (
            side("E7", "irc.json", "helper-bot", 900, d(2023, 1, 1), 50, "irc"),
            side(
                "E7",
                "irc.json",
                "user42",
                15,
                d(2023, 1, 5),
                40,
                "irc",
                accounts=["user1", "user2", "user3", "user42"],
            ),
            [],
        ),
        (
            side("E8", "f.csv", "moth", 22, None, 0, "forum", checked=False),
            side("E9", "g.csv", "moth_", 6, d(2024, 1, 1), 10, "forum"),
            [],
        ),
        (
            side("E10", "w.txt", "Li", 120, d(2022, 11, 1), 60, "sms"),
            side("E11", "x.txt", "Lu", 25, d(2023, 4, 1), 60, "sms"),
            [],
        ),
        (
            side("E12", "slack.zip", "dana", 300, d(2020, 1, 1), 700, "irc"),
            side("E13", "disc.json", "d4na", 50, d(2022, 6, 1), 200, "irc"),
            [("E12", "dana", "E14", "dana.k")],
        ),
        (
            side("E15", "e.mbox", "rob@example.org", 14, d(2023, 2, 1), 30, "email"),
            side("E15", "e.mbox", "rob2@example.org", 6, d(2023, 2, 3), 30, "email"),
            [],
        ),
        (
            side("E16", "q.json", "admin", 200, d(2019, 1, 1), 100, "forum"),
            side("E17", "r.json", "newuser", 30, d(2024, 5, 1), 20, "forum"),
            [],
        ),
        (
            side("E18", "t.txt", "Sam", 60, d(2023, 1, 1), 30, "sms", checked=False),
            side("E19", "u.json", "sam_", 20, d(2023, 2, 1), 30, "irc"),
            [],
        ),
    ]
    out = []
    for k, q, links in cases:
        out.append(
            PlanReviewRequest(
                known=k,
                questioned=q,
                phrase=True,
                links=[
                    ReviewLink(a=ReviewRef(file_id=a, account=b), b=ReviewRef(file_id=c, account=e))
                    for a, b, c, e in links
                ],
            )
        )
    return out


# ------------------------------------------------------------------ A5 lines (synthetic)
def alternatives_cases(n: int) -> list[tuple[str, list[AlternativeLine]]]:
    """The lines the workspace writes under a blocked pair: exhibit id, file name, count."""
    exts = ["json", "txt", "mbox", "csv", "zip"]
    out = []
    for i in range(n):
        lines = []
        for j in range(RNG.randint(1, 3)):
            fid = f"E{RNG.randint(1, 12)}"
            fname = f"{word()}-{word()}.{RNG.choice(exts)}"
            count = f"{RNG.randint(5, 4000):,}"
            lines.append(
                AlternativeLine(
                    id="abc"[j],
                    text=f"in {fid}, {fname}, {count} messages",
                    keep=[fid, fname, count],
                )
            )
        out.append(("known" if i % 3 else "questioned", lines))
    return out


# ------------------------------------------------------------------ run
def proposal_shape(raw: dict[str, Any]) -> dict[str, Any]:
    """What the model's mapping reply looked like, as codes and counts only (no paths, no
    reasons): an empty reply (also what the server sends when it could not parse one), the
    roles read from it, how many other keys it had, and why each reason failed."""
    mapping, reasons = read_proposal(raw)
    return {
        "reply_empty": not raw,
        "roles_read": sorted(r for r in mapping if r in ROLES),
        "n_other_keys": sum(r not in ROLES for r in mapping),
        "reason_problems": {
            r: p for r in sorted(mapping) if r in ROLES and (p := reason_problem(reasons.get(r)))
        },
    }


def timed(fn: Any, *args: Any) -> tuple[Any, float]:
    t0 = time.perf_counter()
    try:
        out = fn(*args)
    except Exception as e:
        out = e
    return out, time.perf_counter() - t0


def lat(xs: list[float]) -> dict[str, float | None]:
    if not xs:
        return {"p50_s": None, "p95_s": None, "n": 0}
    s = sorted(xs)
    return {
        "p50_s": round(statistics.median(s), 2),
        "p95_s": round(s[min(len(s) - 1, int(0.95 * len(s)))], 2),
        "n": len(s),
    }


def main() -> None:
    url = os.environ.get("TEXTSTYLE_AGENT_URL")
    if not url:
        raise SystemExit("set TEXTSTYLE_AGENT_URL (the agent server's /extract URL)")
    describer, mapper, phraser = describer_from_env(), mapper_from_env(), phraser_from_env()
    alt_phraser = alternatives_phraser_from_env()
    assert describer and mapper and phraser and alt_phraser
    report: dict[str, Any] = {
        "battery_start_pct": battery(),
        "started": datetime.now(UTC).isoformat(),
    }

    # A4
    a4: list[dict[str, Any]] = []
    a4_lat: list[float] = []
    for kind in LAYOUTS:
        data, author, text = layout_rows(kind)
        s = file_structure(data, max_bytes=10_000_000)
        heur = propose(s, None)
        raw_seen: list[dict[str, Any]] = []

        def recording(
            structure: dict[str, Any], seen: list[dict[str, Any]] = raw_seen, call: Any = mapper
        ) -> dict[str, Any]:
            out: dict[str, Any] = call(structure)
            seen.append(out)
            return out

        res, dt = timed(propose, s, recording)
        a4_lat.append(dt)
        if isinstance(res, Exception):
            a4.append({"layout": kind, "error": type(res).__name__})
            continue
        m = res.mapping
        a4.append(
            {
                "layout": kind,
                "source": res.source,
                "assistant": res.assistant,
                "rejected_because": res.rejected_because,
                "author_correct": m is not None and m.speaker == author,
                "text_correct": m is not None and m.text == text,
                "rules_author_correct": heur.mapping is not None and heur.mapping.speaker == author,
                "rules_text_correct": heur.mapping is not None and heur.mapping.text == text,
                "alternatives_roles": sorted(res.alternatives),
                "reply_shape": proposal_shape(raw_seen[0]) if raw_seen else None,
            }
        )
        print(
            f"A4 {kind}: {res.source}/{res.assistant} "
            f"author={a4[-1]['author_correct']} text={a4[-1]['text_correct']} {dt:.1f}s",
            flush=True,
        )

    # A3
    a3: list[dict[str, Any]] = []
    a3_lat: list[float] = []
    for f in facts_cases(18):
        out, dt = timed(describer, f.model_dump(mode="json"))
        a3_lat.append(dt)
        if isinstance(out, Exception):
            a3.append({"error": type(out).__name__})
            continue
        problems = check_sentence(clean_sentence(out), f)
        a3.append(
            {
                "format": f.format,
                "dated": f.first_message_date is not None,
                "accepted": not problems,
                "rejected_because": problems,
            }
        )
        print(f"A3 {f.format}: accepted={not problems} {problems} {dt:.1f}s", flush=True)

    # A7
    a7: list[dict[str, Any]] = []
    a7_lat: list[float] = []
    for body in review_cases():
        warnings = review(body)
        if not warnings:
            a7.append({"n_warnings": 0, "skipped": "no_warnings"})
            continue
        ans, dt = timed(
            phraser, [{"id": w.id, "text": w.text, "action": w.action} for w in warnings]
        )
        a7_lat.append(dt)
        if isinstance(ans, Exception):
            a7.append({"n_warnings": len(warnings), "error": type(ans).__name__})
            continue
        _, problems = apply_phrasing(warnings, ans)
        a7.append(
            {
                "n_warnings": len(warnings),
                "warning_ids": [w.id for w in warnings],
                "accepted": not problems,
                "rejected_because": problems,
            }
        )
        print(
            f"A7 {len(warnings)} warnings: accepted={not problems} {problems} {dt:.1f}s", flush=True
        )

    # A5
    a5: list[dict[str, Any]] = []
    a5_lat: list[float] = []
    for side, lines in alternatives_cases(12):
        ans, dt = timed(alt_phraser, side, [{"id": o.id, "text": o.text} for o in lines])
        a5_lat.append(dt)
        if isinstance(ans, Exception):
            a5.append({"n_lines": len(lines), "error": type(ans).__name__})
            continue
        _, problems = apply_alternatives_phrasing(lines, ans)
        a5.append(
            {
                "side": side,
                "n_lines": len(lines),
                "accepted": not problems,
                "rejected_because": problems,
            }
        )
        print(f"A5 {len(lines)} lines: accepted={not problems} {problems} {dt:.1f}s", flush=True)

    def rate(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
        ok = [r for r in rows if key in r]
        return {"k": sum(bool(r[key]) for r in ok), "n": len(ok)}

    report["battery_end_pct"] = battery()
    report["finished"] = datetime.now(UTC).isoformat()
    report["model"] = "agent/server.py default (Qwen2.5-7B-Instruct-4bit, MLX)"
    report["A4_mapping"] = {
        "cases": a4,
        "latency": lat(a4_lat),
        "assistant_used": sum(r.get("source") == "assistant" for r in a4),
        "author_correct": rate(a4, "author_correct"),
        "text_correct": rate(a4, "text_correct"),
        "rules_author_correct": rate(a4, "rules_author_correct"),
        "rules_text_correct": rate(a4, "rules_text_correct"),
        "rejection_codes": dict(Counter(c for r in a4 for c in r.get("rejected_because", []))),
    }
    report["A3_describe"] = {
        "cases": a3,
        "latency": lat(a3_lat),
        "accepted": rate(a3, "accepted"),
        "rejection_codes": dict(Counter(c for r in a3 for c in r.get("rejected_because", []))),
    }
    report["A7_phrasing"] = {
        "cases": a7,
        "latency": lat(a7_lat),
        "accepted": rate(a7, "accepted"),
        "rejection_codes": dict(Counter(c for r in a7 for c in r.get("rejected_because", []))),
    }
    report["A5_alternatives"] = {
        "cases": a5,
        "latency": lat(a5_lat),
        "accepted": rate(a5, "accepted"),
        "rejection_codes": dict(Counter(c for r in a5 for c in r.get("rejected_because", []))),
    }
    report["note"] = (
        "Synthetic inputs only; tiny n (one run, one seed). Rates are descriptive, "
        "not estimates of real-case performance."
    )
    blob = json.dumps(report, indent=2, sort_keys=True)
    h = hashlib.sha256(blob.encode()).hexdigest()[:8]
    out_dir = ROOT / "artifacts" / "analyses" / f"agent_trial-{h}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(blob + "\n")
    print(f"wrote {out_dir.relative_to(ROOT)}/report.json")


if __name__ == "__main__":
    main()
