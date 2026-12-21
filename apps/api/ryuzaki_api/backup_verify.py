"""Offline verification of a portable case backup (roadmap FF11).

    python -m ryuzaki_api.backup_verify BACKUP [--expect-manifest-sha256 HEX]

BACKUP is the backup ZIP or a folder it was extracted into. Like the RP09 exhibit verifier
(exhibit_verify.py, whose path rules, SHA256SUMS form and canonical JSON this reuses) it needs
no server, no network and nothing outside the Python standard library besides that module
(copy both files out to run it elsewhere). Entries are hashed as they stream, so a backup of
any size is checked in bounded memory. It checks that:

1. `paths`: the archive is readable and complete, and holds only `backup.json`, `SHA256SUMS`,
   `trail/case-trail.jsonl` and files under `case/`, each a safe relative path, once;
2. `checksums`: `SHA256SUMS` lists every other file exactly once, each with its SHA-256;
3. `manifest`: `backup.json` is canonical JSON and `version` a backup version this reads;
4. `files`: the files under `case/` are exactly the manifest's (path, size, SHA-256), listed
   once each, and their LE03 scope digest is the manifest's `scope_sha256`;
5. `identity`: `case/case.json` is the manifest's case, and its exhibit ids are unique;
6. `trail`: the case's audit entries match the manifest's hash, count and head, each entry
   still hashes to its `entry_sha256`, sequence numbers rise, and entries adjacent in the
   source chain link (`prev_sha256`);
7. with `--expect-manifest-sha256`, `recorded`: the manifest is the one recorded when the
   backup was made (`case_backup_created` in the source case history). Without it a backup
   rewritten consistently can't be told from the original: the hashes are not a signature.

Each failed check names its refusal code (`altered`, `incomplete`, `moved_prefix`,
`duplicate_id`, `unsupported_version`, `not_recorded`). It prints one JSON object (`ok`,
`manifest_sha256`, `case_id`, `checks`) and exits 0 when every check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .exhibit_verify import _canonical, _parse_sums, _safe

canonical = _canonical

MANIFEST = "backup.json"
SUMS = "SHA256SUMS"
TRAIL = "trail/case-trail.jsonl"
CASE_PREFIX = "case/"
BACKUP_VERSIONS = ("case-backup-v1",)
MAX_ENTRIES = 200_000
MAX_SMALL_BYTES = 64 * 1024 * 1024  # manifest, sums, trail and case.json are read whole
_CHUNK = 1 << 20
_JOB_EVENTS = frozenset({"report_exported", "comparison_deleted"})
_CASE_ID = re.compile(r"^[0-9a-f]{32}$")
_GENESIS = "0" * 64


class _Entry:
    __slots__ = ("sha256", "size", "small")

    def __init__(self, sha256: str, size: int, small: bytes | None) -> None:
        self.sha256, self.size, self.small = sha256, size, small


class _Read:
    def __init__(self) -> None:
        self.entries: dict[str, _Entry] = {}
        self.problems: list[tuple[str, str]] = []  # (code, detail)


def _keep_small(name: str) -> bool:
    return name in (MANIFEST, SUMS, TRAIL, CASE_PREFIX + "case.json")


def _digest(chunks: Iterator[bytes], keep: bool) -> tuple[str, int, bytes | None]:
    h, n, buf = hashlib.sha256(), 0, bytearray() if keep else None
    for c in chunks:
        h.update(c)
        n += len(c)
        if buf is not None and n <= MAX_SMALL_BYTES:
            buf += c
    return h.hexdigest(), n, bytes(buf) if buf is not None and n <= MAX_SMALL_BYTES else None


def _read_zip(path: Path) -> _Read:
    out = _Read()
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        out.problems.append(("incomplete", "not a complete ZIP archive (truncated or damaged)"))
        return out
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            out.problems.append(("out_of_policy", "too many entries"))
            return out
        for info in infos:
            name = info.filename
            if info.is_dir():
                continue
            if not _safe(name) or (info.external_attr >> 16) & 0o170000 == 0o120000:
                out.problems.append(("moved_prefix", f"unsafe entry {json.dumps(name)}"))
                continue
            if name in out.entries:
                out.problems.append(("duplicate_id", f"duplicate entry {json.dumps(name)}"))
                continue

            def chunks(i: zipfile.ZipInfo = info) -> Iterator[bytes]:
                with zf.open(i) as f:
                    while c := f.read(_CHUNK):
                        yield c

            try:
                sha, size, small = _digest(chunks(), _keep_small(name))
            except (zipfile.BadZipFile, zlib.error, EOFError, OSError) as e:
                code = "altered" if "CRC" in str(e) else "incomplete"
                out.problems.append((code, f"entry {json.dumps(name)} cannot be read whole"))
                continue
            out.entries[name] = _Entry(sha, size, small)
    return out


def _read_dir(root: Path) -> _Read:
    out = _Read()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            out.problems.append(("moved_prefix", f"link {json.dumps(rel)}"))
        elif p.is_file():
            if len(out.entries) >= MAX_ENTRIES:
                out.problems.append(("out_of_policy", "too many files"))
                break

            def chunks(q: Path = p) -> Iterator[bytes]:
                with q.open("rb") as f:
                    while c := f.read(_CHUNK):
                        yield c

            out.entries[rel] = _Entry(*_digest(chunks(), _keep_small(rel)))
    return out


def read_backup(path: Path) -> _Read:
    return _read_dir(path) if path.is_dir() else _read_zip(path)


# -- checks -----------------------------------------------------------------------------------

_Check = tuple[bool, str, str | None]  # ok, detail, refusal code when not ok


def _check_paths(r: _Read) -> _Check:
    problems = list(r.problems)
    for name in r.entries:
        if name not in (MANIFEST, SUMS, TRAIL) and not name.startswith(CASE_PREFIX):
            problems.append(("moved_prefix", f"outside the backup layout: {json.dumps(name)}"))
    if not problems:
        return True, f"{len(r.entries)} entries, only the backup layout", None
    codes = [c for c, _ in problems]
    code = next(
        c
        for c in ("incomplete", "altered", "moved_prefix", "duplicate_id", "out_of_policy")
        if c in codes
    )
    return False, "; ".join(d for _, d in problems[:12]), code


def _check_sums(r: _Read) -> _Check:
    raw = r.entries.get(SUMS)
    if raw is None or raw.small is None:
        return False, "SHA256SUMS is missing", "incomplete"
    sums, bad = _parse_sums(raw.small)
    others = sorted(n for n in r.entries if n != SUMS)
    missing = sorted(n for n in sums if n not in r.entries)
    unlisted = [n for n in others if n not in sums]
    changed = [n for n in others if n in sums and r.entries[n].sha256 != sums[n]]
    detail = [
        "; ".join(sorted(set(bad))),
        "missing: " + ", ".join(missing[:12]),
        "not listed: " + ", ".join(unlisted[:12]),
        "changed: " + ", ".join(changed[:12]),
    ]
    detail = [d for d in detail if d and not d.endswith(": ")]
    if not detail:
        return True, f"{len(sums)} files match SHA256SUMS", None
    return False, "; ".join(detail), "incomplete" if missing else "altered"


def _parse_manifest(r: _Read) -> tuple[dict[str, Any] | None, _Check]:
    e = r.entries.get(MANIFEST)
    if e is None or e.small is None:
        return None, (False, "backup.json is missing", "incomplete")
    try:
        parsed = json.loads(e.small.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        return None, (False, "backup.json is not a JSON object", "altered")
    if _canonical(parsed).encode("utf-8") != e.small:
        return None, (False, "backup.json is not in canonical form", "altered")
    return parsed, (True, "canonical JSON", None)


def _check_version(m: dict[str, Any]) -> _Check:
    v = m.get("schema_version")
    if v in BACKUP_VERSIONS:
        return True, str(v), None
    return False, f"backup version {json.dumps(v)} is not one this reads", "unsupported_version"


def scope_digest(rows: list[tuple[str, int, str]]) -> str:
    """LE03's purge scope digest (ryuzaki_core.lifecycle.scope_digest), stdlib only."""
    return hashlib.sha256(json.dumps(sorted(rows), separators=(",", ":")).encode()).hexdigest()


def _check_files(r: _Read, m: dict[str, Any]) -> _Check:
    listed = m.get("files")
    if not isinstance(listed, list):
        return False, "the manifest has no file list", "altered"
    named: dict[str, tuple[int, str]] = {}
    repeated: list[str] = []
    for f in listed:
        p = f.get("path") if isinstance(f, dict) else None
        if not isinstance(p, str) or not _safe(p):
            return False, "a malformed file entry", "altered"
        if p in named:
            repeated.append(p)
        named[p] = (f.get("size"), f.get("sha256"))
    if repeated:
        return False, "listed twice: " + ", ".join(repeated[:12]), "duplicate_id"
    have = {n[len(CASE_PREFIX) :]: e for n, e in r.entries.items() if n.startswith(CASE_PREFIX)}
    missing = sorted(p for p in named if p not in have)
    changed = sorted(
        p
        for p, (size, sha) in named.items()
        if p in have and (have[p].size, have[p].sha256) != (size, sha)
    )
    extra = sorted(p for p in have if p not in named)
    rows = [(p, int(s), str(h)) for p, (s, h) in named.items() if isinstance(s, int)]
    digest_ok = scope_digest(rows) == m.get("scope_sha256")
    detail = [
        "missing: " + ", ".join(missing[:12]),
        "changed: " + ", ".join(changed[:12]),
        "not in the manifest: " + ", ".join(extra[:12]),
        "" if digest_ok else "scope digest does not match the file list",
    ]
    detail = [d for d in detail if d and not d.endswith(": ")]
    if not detail:
        return True, f"{len(named)} case files match the manifest", None
    return False, "; ".join(detail), "incomplete" if missing else "altered"


def exhibit_ids(case: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for key in ("files", "artifacts", "device_logs"):
        rows = case.get(key)
        if isinstance(rows, list):
            out.extend(str(x.get("file_id")) for x in rows if isinstance(x, dict))
    return out


def _check_identity(r: _Read, m: dict[str, Any]) -> _Check:
    e = r.entries.get(CASE_PREFIX + "case.json")
    if e is None or e.small is None:
        return False, "case/case.json is missing", "incomplete"
    try:
        case = json.loads(e.small.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False, "case/case.json is not JSON", "altered"
    want = m.get("case_id")
    if not isinstance(want, str) or not _CASE_ID.fullmatch(want):
        return False, "the manifest names no valid case id", "altered"
    if not isinstance(case, dict) or case.get("case_id") != want:
        return False, "case/case.json belongs to another case than the manifest", "moved_prefix"
    ids = exhibit_ids(case)
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        return False, "exhibit ids repeated: " + ", ".join(dup[:12]), "duplicate_id"
    n = len(ids)
    return True, f"case {want[:8]}, {n} exhibit{'' if n == 1 else 's'} with unique ids", None


def entry_hash(entry: dict[str, Any]) -> str:
    """The audit trail's entry hash (audit.py `_entry_hash`), stdlib only."""
    body = {k: v for k, v in entry.items() if k != "entry_sha256"}
    return hashlib.sha256(_canonical(body).encode("utf-8")).hexdigest()


def trail_entries(raw: bytes) -> list[dict[str, Any]] | None:
    try:
        rows = [json.loads(x) for x in raw.decode("utf-8").splitlines() if x]
    except (UnicodeDecodeError, ValueError):
        return None
    return rows if all(isinstance(x, dict) for x in rows) else None


def check_trail_entries(entries: list[dict[str, Any]], case_id: str) -> list[str]:
    """Problems of a case's slice of an audit trail (empty = every entry checks out)."""
    bad: list[str] = []
    prev: dict[str, Any] | None = None
    for i, x in enumerate(entries, start=1):
        if x.get("entry_sha256") != entry_hash(x):
            bad.append(f"entry {i}: content does not match its hash")
        if x.get("case_id") != case_id and x.get("event") not in _JOB_EVENTS:
            bad.append(f"entry {i}: belongs to another case")
        seq = x.get("seq")
        if not isinstance(seq, int) or (prev is not None and seq <= prev["seq"]):
            bad.append(f"entry {i}: out of sequence")
        elif (
            prev is not None
            and seq == prev["seq"] + 1
            and x.get("prev_sha256") != prev.get("entry_sha256")
        ):
            bad.append(f"entry {i}: does not follow the entry before it")
        elif seq == 0 and x.get("prev_sha256") != _GENESIS:
            bad.append(f"entry {i}: first entry does not start the chain")
        if isinstance(seq, int):
            prev = x
    return bad


def _check_trail(r: _Read, m: dict[str, Any]) -> _Check:
    t = m.get("trail")
    e = r.entries.get(TRAIL)
    if not isinstance(t, dict):
        return False, "the manifest has no trail record", "altered"
    if e is None or e.small is None:
        return False, "trail/case-trail.jsonl is missing", "incomplete"
    if e.sha256 != t.get("sha256"):
        return False, "the trail does not match the manifest's hash", "altered"
    entries = trail_entries(e.small)
    if entries is None:
        return False, "the trail is not JSON lines", "altered"
    bad = check_trail_entries(entries, str(m.get("case_id")))
    last = entries[-1] if entries else {}
    if (
        len(entries) != t.get("n_entries")
        or (entries[0].get("seq") if entries else None) != t.get("first_seq")
        or last.get("seq") != t.get("last_seq")
        or last.get("entry_sha256") != t.get("head_sha256")
    ):
        bad.append("count, range or head differ from the manifest")
    if bad:
        return False, "; ".join(bad[:12]), "altered"
    span = f", seq {t.get('first_seq')} to {t.get('last_seq')}" if entries else ""
    return True, f"{len(entries)} audit entries check out{span}", None


def verify_read(r: _Read, expect: str | None = None) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def check(name: str, result: _Check) -> None:
        checks.append({"name": name, "ok": result[0], "detail": result[1], "code": result[2]})

    check("paths", _check_paths(r))
    check("checksums", _check_sums(r))
    manifest, parsed = _parse_manifest(r)
    check("manifest", parsed)
    if manifest is not None:
        check("version", _check_version(manifest))
        check("files", _check_files(r, manifest))
        check("identity", _check_identity(r, manifest))
        check("trail", _check_trail(r, manifest))
    raw = r.entries.get(MANIFEST)
    manifest_sha = raw.sha256 if raw is not None else None
    if expect is not None:
        ok = manifest_sha == expect.strip().lower()
        check(
            "recorded",
            (
                ok,
                "the manifest is the one recorded at export"
                if ok
                else "the manifest is not the one recorded at export",
                None if ok else "not_recorded",
            ),
        )
    case_id = manifest.get("case_id") if manifest is not None else None
    return {
        "ok": all(c["ok"] for c in checks),
        "manifest_sha256": manifest_sha,
        "case_id": case_id if isinstance(case_id, str) else None,
        "checks": checks,
    }


def verify(path: Path, expect: str | None = None) -> dict[str, Any]:
    return verify_read(read_backup(path), expect)


def extract_case(path: Path, dest: Path) -> int:
    """Write the `case/` files of a verified backup ZIP into the empty folder `dest`; returns
    the number written. Paths are re-checked; the caller re-checks the bytes."""
    n = 0
    with zipfile.ZipFile(path) as zf:
        for info in zf.infolist():
            name = info.filename
            if info.is_dir() or not name.startswith(CASE_PREFIX) or not _safe(name):
                continue
            target = dest / name[len(CASE_PREFIX) :]
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with zf.open(info) as src, target.open("xb") as out:
                while c := src.read(_CHUNK):
                    out.write(c)
            n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="backup_verify", description="Verify a case backup offline.")
    ap.add_argument("backup", type=Path)
    ap.add_argument("--expect-manifest-sha256", dest="expect")
    a = ap.parse_args(argv)
    result = verify(a.backup, a.expect)
    print(json.dumps(result, indent=1, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
