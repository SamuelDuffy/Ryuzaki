"""Validate the email normalizer on REAL email: Enron sent folders.

    uv run python scripts/validate_normalizer.py [--users 40] [--out artifacts/analyses]

For every sent message of a seeded sample of Enron mailboxes it cleans the body two ways:
  importer: textstyle_core.ingest.importers (the case-upload normalizer, incl. per-sender
            repeated-signature removal),
  adapter:  textstyle_eval.datasets.enron_email (the benchmark adapter's rules + signature
            removal), the reference that the published Enron results used,
and reports what each leaves behind: residual quote/forward markers, residual repeated
signature blocks, empty outputs, length, and agreement between the two.
Writes counts only (no text, no names) to <out>/normalizer_validation-<hash8>/report.json.
"""

from __future__ import annotations

import argparse
import email
import hashlib
import json
import re
from collections import defaultdict
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path
from typing import Any

import numpy as np
from textstyle_core.ingest.importers import clean_sender_bodies, strip_email_body
from textstyle_core.normalize import style_view
from textstyle_eval.artifacts.io import write_json
from textstyle_eval.datasets.enron_email import (
    SENT_FOLDERS,
    _plain_body,
    authored_text,
    repeated_suffix_lengths,
)

MAILDIR = Path("data/raw/enron/maildir")
# Markers of material the sender did not write in this message.
RESIDUAL = {
    "original_message": re.compile(r"-{2,}\s*Original Message\s*-{2,}", re.I),
    "forwarded_by": re.compile(r"-{3,}\s*Forwarded by|Forwarded message|Begin forwarded", re.I),
    "lotus_header": re.compile(r"^.{1,120}\son\s\d{1,2}/\d{1,2}/\d{2,4}\s+\d{1,2}:\d{2}", re.M),
    "from_sent_block": re.compile(r"^\s*From:\s.+\n\s*(?:Sent|To|Date):", re.M | re.I),
    "to_cc_block": re.compile(r"^\s*To:\s.*\n\s*cc:", re.M | re.I),
    "wrote_line": re.compile(r"^On .{0,200}wrote:\s*$", re.M | re.I),
    "gt_quoted_line": re.compile(r"^\s*>", re.M),
}


def adapter_clean(bodies: list[str]) -> list[str]:
    texts = [authored_text(b) for b in bodies]
    cuts = repeated_suffix_lengths(texts)
    out = []
    for t, c in zip(texts, cuts, strict=True):
        lines = t.split("\n")
        out.append("\n".join(lines[: len(lines) - c]).strip() if c else t)
    return out


def stats(by_sender: dict[str, list[str]]) -> dict[str, Any]:
    texts = [t for ts in by_sender.values() for t in ts]
    n = len(texts)
    sig_left = 0
    for ts in by_sender.values():
        nonempty = [t for t in ts if t]
        sig_left += sum(1 for c in repeated_suffix_lengths(nonempty) if c > 0)
    return {
        "n_messages": n,
        "n_empty": sum(1 for t in texts if not t),
        "mean_chars": float(np.mean([len(t) for t in texts])) if n else None,
        "residual_markers": {
            k: sum(1 for t in texts if rx.search(t)) for k, rx in RESIDUAL.items()
        },
        "messages_with_any_residual_marker": sum(
            1 for t in texts if any(rx.search(t) for rx in RESIDUAL.values())
        ),
        "messages_still_ending_in_repeated_signature": sig_left,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--users", type=int, default=40)
    ap.add_argument("--seed", type=int, default=13)
    ap.add_argument("--out", type=Path, default=Path("artifacts/analyses"))
    a = ap.parse_args()
    users = sorted(p.name for p in MAILDIR.iterdir() if p.is_dir())
    pick = sorted(
        np.random.default_rng(a.seed).choice(users, size=min(a.users, len(users)), replace=False)
    )
    raw: dict[str, list[str]] = defaultdict(list)
    n_files = n_no_body = 0
    for u in pick:
        for folder in SENT_FOLDERS:
            d = MAILDIR / u / folder
            if not d.is_dir():
                continue
            for f in sorted(d.iterdir()):
                if not f.is_file():
                    continue
                n_files += 1
                msg = email.message_from_bytes(f.read_bytes(), policy=policy.default)
                if not isinstance(msg, EmailMessage):
                    continue
                body = _plain_body(msg)
                sender = parseaddr(str(msg.get("From") or ""))[1].lower()
                if not body or not sender:
                    n_no_body += 1
                    continue
                key = hashlib.sha256(f"{u}|{sender}".encode()).hexdigest()[:12]
                raw[key].append(style_view(body))
    imp = {k: clean_sender_bodies([strip_email_body(b) for b in bs]) for k, bs in raw.items()}
    ref = {k: adapter_clean(bs) for k, bs in raw.items()}
    pairs = [(x, y) for k in raw for x, y in zip(imp[k], ref[k], strict=True)]
    report = {
        "dataset": "enron maildir sent folders (CMU May 2015)",
        "n_mailboxes": len(pick),
        "n_senders": len(raw),
        "n_files_read": n_files,
        "n_without_plain_body_or_sender": n_no_body,
        "raw_uncleaned": stats(raw),
        "importer": stats(imp),
        "adapter_reference": stats(ref),
        "agreement": {
            "identical": sum(1 for x, y in pairs if x == y),
            "importer_longer": sum(1 for x, y in pairs if len(x) > len(y)),
            "importer_shorter": sum(1 for x, y in pairs if len(x) < len(y)),
            "n": len(pairs),
        },
        "seed": a.seed,
    }
    h = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:8]
    out = a.out / f"normalizer_validation-{h}"
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "report.json", report)
    print(out)
    print(json.dumps({k: report[k] for k in ("n_mailboxes", "n_senders", "agreement")}, indent=1))
    for name in ("raw_uncleaned", "importer", "adapter_reference"):
        s = report[name]
        resid = s["messages_with_any_residual_marker"]
        sig = s["messages_still_ending_in_repeated_signature"]
        print(
            f"{name:18} msgs {s['n_messages']:6}  any-residual {resid:6}  sig-left {sig:6}"
            f"  empty {s['n_empty']:5}  mean_chars {s['mean_chars']:.0f}  {s['residual_markers']}"
        )


if __name__ == "__main__":
    main()
