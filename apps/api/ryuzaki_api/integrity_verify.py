"""Hash-chain checks and offline verification of an integrity report (FF13).

    python -m ryuzaki_api.integrity_verify PACKAGE [--anchor OLDER_REPORT.json]
        [--audit-log audit.jsonl] [--custody custody.json] [--lifecycle lifecycle.json]

PACKAGE is a verification package ZIP (from Settings > Integrity or Case > Reports > Integrity),
a folder it was extracted into, or a bare `report.json`. Needs no server, no network and nothing
outside the Python standard library: this file can be copied out and run on its own. It checks:

1. the report is canonical JSON whose `report_sha256` matches its other fields;
2. every log the package (or a flag) supplies: numbering, each entry's link to the one before
   it and each entry's own hash, naming the first entry that fails;
3. each supplied log against the head the report attests: the log must still hold that entry,
   unchanged, at the same position (a shorter log was truncated or rolled back, a different
   entry there was rewritten);
4. with `--anchor`, the report's heads against an older report's heads the same way, so a log
   cut back between the two reports is found;
5. for a case report and a supplied audit trail, that the trail holds the case's entries the
   report lists (count and digest).

It prints one JSON object (`ok`, `report_sha256`, `checks`) and exits 0 when every check passes,
1 otherwise.

What a pass does NOT prove (also in every report's `limits`): a hash chain is not a signature.
Anyone who can write the files can rewrite a whole log and recompute every hash; only a head
recorded somewhere they cannot reach (an earlier report kept apart, a printed hash) shows that.
Entries after the last such head are chained but not anchored. The chain says nothing about
whether what was recorded is true.

The API (integrity.py) uses the same functions, so the service and this verifier agree.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

REPORT_VERSION = "integrity-report-v1"
REPORT = "report.json"
GENESIS = "0" * 64
MAX_PROBLEMS = 50
MAX_PACKAGE_BYTES = 1 << 30
BAD_HEAD = frozenset({"truncated", "diverged"})

# Each log: where numbering starts, and the field names of its chain.
LOGS: dict[str, dict[str, Any]] = {
    "audit_trail": {"first_seq": 0, "hash": "entry_sha256", "file": "audit.jsonl"},
    "custody": {"first_seq": 1, "hash": "event_sha256", "file": "custody.json"},
    "lifecycle": {"first_seq": 1, "hash": "event_sha256", "file": "lifecycle.json"},
}

# Fixed statements carried in every report (and shown in the UI): what a pass proves, and not.
PROVES = (
    "Every entry in the checked range is numbered in order, follows the entry before it and "
    "still has the content it had when its hash was computed.",
    "Against a saved report: the log still holds the head that report attested, unchanged and "
    "at the same position, so nothing up to that head was removed, reordered or edited since.",
    "Each original exhibit's bytes hash to the SHA-256 the case recorded at intake, and that "
    "hash agrees with the audit trail's entry for the intake (case reports).",
)
DOES_NOT_PROVE = (
    "A hash chain is not a signature: anyone able to write these files can rewrite a whole log "
    "and recompute every hash. Only a head kept somewhere they cannot reach (a saved report "
    "stored apart, a printed hash) exposes that.",
    "Entries after the last anchored head are chained but not anchored: removing the newest "
    "entries is undetectable without a later saved head.",
    "Nothing about whether a recorded fact is true: times come from this computer's clock and "
    "role labels are declared, not authenticated.",
    "Nothing about evidence before intake: the SHA-256 is of the bytes as received.",
    "An audit trail kept in memory exists only while the service runs; it cannot be checked "
    "after a restart.",
    "No installation-level signed checkpoint is made: that is a separately authorized path "
    "and is reported as unavailable.",
)


def sha256_hex(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def entry_digest(entry: dict[str, Any], hash_key: str) -> str:
    return sha256_hex(canonical({k: v for k, v in entry.items() if k != hash_key}))


def report_digest(report: dict[str, Any]) -> str:
    return sha256_hex(canonical({k: v for k, v in report.items() if k != "report_sha256"}))


def entries_digest(heads: list[list[Any]]) -> str:
    """Digest of a list of [seq, entry_sha256] pairs (a case's audit entries)."""
    return sha256_hex(canonical(heads))


# -- reading logs -----------------------------------------------------------------------------


def read_log(log_id: str, data: bytes) -> tuple[list[dict[str, Any]] | None, str | None]:
    """(entries, None), or (None, reason) when the bytes are not a readable log of that kind.
    The audit trail is JSON lines; the custody and lifecycle logs are {"events": [...]}."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "not UTF-8 text"
    if log_id == "audit_trail":
        out: list[dict[str, Any]] = []
        for i, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                return None, f"line {i} is not JSON"
            if not isinstance(row, dict):
                return None, f"line {i} is not a JSON object"
            out.append(row)
        return out, None
    try:
        doc = json.loads(text)
    except json.JSONDecodeError:
        return None, "not JSON"
    events = doc.get("events") if isinstance(doc, dict) else None
    if not isinstance(events, list) or not all(isinstance(e, dict) for e in events):
        return None, "no list of events"
    return events, None


# -- the chain check --------------------------------------------------------------------------


def check_chain(log_id: str, entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The chain check of one log: status, range checked, head, the intact prefix and every
    problem (position = 1-based place in the file, seq = the number the entry should carry)."""
    spec = LOGS[log_id]
    first, key = int(spec["first_seq"]), str(spec["hash"])
    problems: list[dict[str, Any]] = []
    prev = GENESIS
    intact_through: int | None = None
    broken = False
    for i, e in enumerate(entries):
        want = first + i
        here: list[dict[str, Any]] = []
        if e.get("seq") != want:
            here.append(
                {"code": "sequence", "detail": f"numbered {e.get('seq')!r}, expected {want}"}
            )
        if e.get("prev_sha256") != prev:
            here.append({"code": "link", "detail": "does not follow the entry before it"})
        if e.get(key) != entry_digest(e, key):
            here.append({"code": "edited", "detail": "its content does not match its hash"})
        for p in here:
            problems.append({"position": i + 1, "seq": want, **p})
        if here:
            broken = True
        elif not broken:
            intact_through = want
        prev = str(e.get(key, ""))
    last = entries[-1] if entries else None
    status = "empty" if not entries else ("broken" if problems else "intact")
    return {
        "log_id": log_id,
        "status": status,
        "n_entries": len(entries),
        "checked_from_seq": first if entries else None,
        "checked_to_seq": first + len(entries) - 1 if entries else None,
        "head_seq": last.get("seq") if last and isinstance(last.get("seq"), int) else None,
        "head_sha256": str(last.get(key)) if last and last.get(key) else None,
        "intact_through_seq": intact_through,
        "first_problem_seq": problems[0]["seq"] if problems else None,
        "n_problems": len(problems),
        "problems": problems[:MAX_PROBLEMS],
    }


def compare_head(
    log_id: str, entries: list[dict[str, Any]], seq: int | None, sha: str | None
) -> dict[str, Any]:
    """The log against a head attested elsewhere (a saved report). `status`:
    `not_attested` (the report attests no entry), `matches` (the head is the log's last
    entry), `extends` (the log holds it and newer entries: those are chained, not anchored),
    `truncated` (the log ends before it) or `diverged` (a different entry at that position)."""
    spec = LOGS[log_id]
    key = str(spec["hash"])
    out: dict[str, Any] = {"anchored_seq": seq, "anchored_sha256": sha, "unanchored_from_seq": None}
    if seq is None or sha is None:
        first = int(spec["first_seq"])
        return {
            **out,
            "status": "not_attested",
            "unanchored_from_seq": first if entries else None,
            "detail": "The saved report attests no entry of this log.",
        }
    idx = seq - int(spec["first_seq"])
    if idx < 0:
        return {**out, "status": "diverged", "detail": f"The saved head {seq} is out of range."}
    if idx >= len(entries):
        last = int(spec["first_seq"]) + len(entries) - 1
        return {
            **out,
            "status": "truncated",
            "detail": f"The log ends at entry {last}; the saved report attests entry {seq}: "
            "entries were removed or the log was rolled back.",
        }
    if entries[idx].get(key) != sha:
        return {
            **out,
            "status": "diverged",
            "detail": f"Entry {seq} differs from the one the saved report attests: rewritten.",
        }
    if idx == len(entries) - 1:
        return {**out, "status": "matches", "detail": f"Entry {seq} is still the last entry."}
    return {
        **out,
        "status": "extends",
        "unanchored_from_seq": seq + 1,
        "detail": f"Entries after {seq} were added since and are chained but not anchored.",
    }


def anchor_report(log: dict[str, Any], anchor: dict[str, Any] | None) -> dict[str, Any]:
    """Compare a log check (with its head) to the same log in an older report, without the
    log's entries: an older head beyond this head, or the same position with another hash."""
    old = next((x for x in (anchor or {}).get("logs", []) if x.get("key") == log.get("key")), None)
    if old is None:
        return {"status": "not_attested", "detail": "The older report has no such log."}
    oseq, osha = old.get("head_seq"), old.get("head_sha256")
    seq, sha = log.get("head_seq"), log.get("head_sha256")
    if oseq is None:
        return {"status": "not_attested", "detail": "The older report attests no entry."}
    if seq is None or seq < oseq:
        return {
            "status": "truncated",
            "detail": f"The older report attests entry {oseq}; this one ends at {seq}.",
        }
    if seq == oseq and sha != osha:
        return {"status": "diverged", "detail": f"Entry {seq} differs between the two reports."}
    return {
        "status": "matches" if seq == oseq else "extends",
        "detail": "Same head."
        if seq == oseq
        else "Entries were added between the two reports "
        "(the older head's own hash is checked when the log itself is supplied).",
    }


# -- offline verification of a package --------------------------------------------------------


def _read_package(path: Path) -> tuple[dict[str, bytes], list[str]]:
    files: dict[str, bytes] = {}
    if path.is_dir():
        for name in [REPORT, *(str(s["file"]) for s in LOGS.values())]:
            p = path / name
            if p.is_file():
                files[name] = p.read_bytes()
        return files, []
    data = path.read_bytes()
    if len(data) > MAX_PACKAGE_BYTES:
        return files, ["the package is larger than 1 GiB"]
    if not zipfile.is_zipfile(io.BytesIO(data)):
        return {REPORT: data}, []
    problems: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            name = info.filename
            if name.startswith("/") or ".." in name.split("/") or "\\" in name:
                problems.append(f"unsafe path in the package: {name!r}")
                continue
            if name in files:
                problems.append(f"duplicate entry in the package: {name!r}")
                continue
            if info.file_size > MAX_PACKAGE_BYTES:
                problems.append(f"entry too large: {name!r}")
                continue
            files[name] = zf.read(info)
    return files, problems


class _Checks:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    def add(self, name: str, ok: bool, detail: str) -> None:
        self.rows.append({"check": name, "ok": ok, "detail": detail})


def _load_report(files: dict[str, bytes], out: _Checks) -> dict[str, Any] | None:
    raw = files.get(REPORT)
    if raw is None:
        out.add("report", False, f"no {REPORT} in the package")
        return None
    try:
        report = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        out.add("report", False, f"{REPORT} is not JSON")
        return None
    if not isinstance(report, dict) or report.get("report_version") != REPORT_VERSION:
        out.add("report", False, f"not an {REPORT_VERSION} report")
        return None
    digest = report_digest(report)
    if digest != report.get("report_sha256"):
        out.add("report", False, "report_sha256 does not match the report's content (altered)")
    else:
        out.add("report", True, f"report_sha256 {digest} matches its content")
    return report


def _check_log(
    report: dict[str, Any],
    log_id: str,
    data: bytes,
    attested: dict[str, Any] | None,
    out: _Checks,
) -> None:
    name = str(LOGS[log_id]["file"])
    entries, why = read_log(log_id, data)
    if entries is None:
        out.add(log_id, False, f"{name} is unreadable: {why}")
        return
    chain = check_chain(log_id, entries)
    if chain["status"] == "broken":
        p = chain["problems"][0]
        out.add(
            log_id,
            False,
            f"chain broken at entry {p['seq']} (line {p['position']}): {p['detail']}; "
            f"{chain['n_problems']} problem(s), intact through {chain['intact_through_seq']}",
        )
    else:
        out.add(log_id, True, f"{chain['n_entries']} entries, chain intact")
    if attested is None:
        out.add(f"{log_id}_head", False, "the report attests no head for this log")
        return
    head = compare_head(log_id, entries, attested.get("head_seq"), attested.get("head_sha256"))
    out.add(f"{log_id}_head", head["status"] not in BAD_HEAD, head["detail"])
    if log_id == "audit_trail" and report.get("case_trail"):
        _check_case_trail(report, entries, out)


def _check_case_trail(report: dict[str, Any], entries: list[dict[str, Any]], out: _Checks) -> None:
    ct = report["case_trail"]
    through = ct.get("through_seq")
    mine = [
        [e.get("seq"), e.get("entry_sha256")]
        for e in entries
        if e.get("case_id") == report.get("case_id")
        and isinstance(e.get("seq"), int)
        and through is not None
        and e["seq"] <= through
    ]
    ok = len(mine) == ct.get("n_entries") and entries_digest(mine) == ct.get("entries_sha256")
    out.add(
        "case_trail",
        ok,
        f"the trail holds the case's {len(mine)} entries the report lists"
        if ok
        else f"the trail holds {len(mine)} entries of this case through entry {through}; the "
        f"report lists {ct.get('n_entries')} (or their digest differs)",
    )


def _check_anchor(anchor: Path, logs: dict[Any, dict[str, Any]], out: _Checks) -> None:
    try:
        old = json.loads(anchor.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        out.add("anchor", False, "the older report is not readable JSON")
        return
    if not isinstance(old, dict) or report_digest(old) != old.get("report_sha256"):
        out.add("anchor", False, "the older report's report_sha256 does not match (altered)")
        return
    for x in logs.values():
        r = anchor_report(x, old)
        out.add(f"anchor_{x.get('key')}", r["status"] not in BAD_HEAD, r["detail"])


def verify(
    package: Path,
    anchor: Path | None = None,
    extra: dict[str, Path] | None = None,
) -> dict[str, Any]:
    out = _Checks()
    files, problems = _read_package(package)
    for p in problems:
        out.add("package", False, p)
    for log_id, path in (extra or {}).items():
        files[str(LOGS[log_id]["file"])] = path.read_bytes()
    report = _load_report(files, out)
    if report is None:
        return {"ok": False, "report_sha256": None, "checks": out.rows}
    logs = {x.get("key"): x for x in report.get("logs", []) if isinstance(x, dict)}
    for log_id, spec in LOGS.items():
        data = files.get(str(spec["file"]))
        if data is not None:
            _check_log(report, log_id, data, logs.get(_key_for(report, log_id)), out)
    if anchor is not None:
        _check_anchor(anchor, logs, out)
    return {
        "ok": all(c["ok"] for c in out.rows),
        "report_sha256": report_digest(report),
        "checks": out.rows,
    }


def _key_for(report: dict[str, Any], log_id: str) -> str:
    """A log's key inside a report: `audit_trail`, or `<case_id>/custody` for a case log."""
    if log_id == "audit_trail":
        return "audit_trail"
    return f"{report.get('case_id')}/{log_id}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify a Ryuzaki integrity report offline.")
    ap.add_argument("package", type=Path, help="verification package ZIP, folder or report.json")
    ap.add_argument("--anchor", type=Path, help="an older saved report of the same scope")
    ap.add_argument("--audit-log", type=Path, help="the deployment audit trail (JSON lines)")
    ap.add_argument("--custody", type=Path, help="a case's custody.json")
    ap.add_argument("--lifecycle", type=Path, help="a case's lifecycle.json")
    a = ap.parse_args(argv)
    extra = {
        k: v
        for k, v in (
            ("audit_trail", a.audit_log),
            ("custody", a.custody),
            ("lifecycle", a.lifecycle),
        )
        if v is not None
    }
    result = verify(a.package, a.anchor, extra)
    print(json.dumps(result, indent=1, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
