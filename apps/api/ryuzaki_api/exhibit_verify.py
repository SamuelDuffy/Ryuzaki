"""Offline verification of an exhibit package (review platform RP09).

    python -m ryuzaki_api.exhibit_verify PACKAGE [--expect-manifest-sha256 HEX] [--extract DIR]

PACKAGE is the package ZIP or a folder it was extracted into. The check needs no server, no
network and nothing outside the Python standard library (this file can be copied out and run
on its own). It checks that:

1. the package holds only safe relative paths (no absolute path, no `..`, no link, no
   duplicate entry);
2. `SHA256SUMS` lists every other file exactly once, and each listed file has that SHA-256;
3. `manifest.json` is canonical JSON (sorted keys, compact, UTF-8), so its hash is stable;
4. the manifest's `files` (originals and derivatives) match the files and `SHA256SUMS`;
5. the embedded case export hashes to the manifest's `export_sha256`;
   and, when the package holds redacted copies, that each is labelled, matches its hash, has its
   instructions, passed leakage report and approval, and that no original is present unless
   its item opted in;
6. with `--expect-manifest-sha256`, the manifest is the one recorded in the case history
   (`exhibit_package_created`). Without it, a package rewritten consistently (files, manifest
   and `SHA256SUMS` together) can't be told from the original: the hash is not a signature.

It prints one JSON object (`ok`, `manifest_sha256`, `checks`) and exits 0 when every check
passes, 1 otherwise. `--extract DIR` writes the files into an empty DIR after a passing check.

`--citations FILE` (a JSON list of cited `ArtifactRef`s, as an assisted feature or the citation
resolver gave them) replays each citation offline: it is `replayed` when the package has an
available item with exactly that ref (case, exhibit, hash, parse revision, locator) and holds
the original with that SHA-256; the answer names the item, the original's path, the locator
and, for a message, its entry in the embedded export. Otherwise it is `unavailable` with one
reason: `ref_malformed`, `not_in_package`, `item_unavailable`, `original_not_included` or
`original_changed`. Every citation must replay for the `citations` check to pass.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

MANIFEST = "manifest.json"
SUMS = "SHA256SUMS"
VIEWER = "viewer.html"
PACKAGE_VERSIONS = ("exhibit-package-v1",)
MAX_FILES = 1000
MAX_TOTAL_BYTES = 1 << 30


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _safe(name: str) -> bool:
    p = PurePosixPath(name)
    return (
        bool(name)
        and not name.startswith("/")
        and "\\" not in name
        and ":" not in name
        and all(part not in ("", ".", "..") for part in p.parts)
    )


class _Read:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.problems: list[str] = []


def _read_zip(data: bytes) -> _Read:
    out = _Read()
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        out.problems.append("not a ZIP archive")
        return out
    total = 0
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_FILES:
            out.problems.append("too many entries")
            return out
        for info in infos:
            name = info.filename
            if info.is_dir():
                continue
            if not _safe(name) or (info.external_attr >> 16) & 0o170000 == 0o120000:
                out.problems.append(f"unsafe entry {json.dumps(name)}")
                continue
            if name in out.files:
                out.problems.append(f"duplicate entry {json.dumps(name)}")
                continue
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                out.problems.append("archive too large")
                return out
            out.files[name] = zf.read(info)
    return out


def _read_dir(root: Path) -> _Read:
    out = _Read()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            out.problems.append(f"link {json.dumps(rel)}")
        elif p.is_file():
            if len(out.files) >= MAX_FILES:
                out.problems.append("too many files")
                break
            out.files[rel] = p.read_bytes()
    return out


def read_package(path: Path) -> _Read:
    return _read_dir(path) if path.is_dir() else _read_zip(path.read_bytes())


def _parse_sums(raw: bytes) -> tuple[dict[str, str], list[str]]:
    sums: dict[str, str] = {}
    bad: list[str] = []
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return {}, ["SHA256SUMS is not UTF-8"]
    for line in text.splitlines():
        digest, sep, name = line.partition("  ")
        if (
            not sep
            or len(digest) != 64
            or any(c not in "0123456789abcdef" for c in digest)
            or not _safe(name)
            or name in sums
        ):
            bad.append("malformed SHA256SUMS line")
            continue
        sums[name] = digest
    return sums, bad


_Check = tuple[bool, str]


def _check_sums(files: dict[str, bytes]) -> _Check:
    sums, bad = _parse_sums(files.get(SUMS, b""))
    if SUMS not in files:
        bad = ["SHA256SUMS is missing"]
    others = sorted(n for n in files if n != SUMS)
    detail = [
        "; ".join(sorted(set(bad))),
        "not listed: " + ", ".join(n for n in others if n not in sums),
        "missing: " + ", ".join(sorted(n for n in sums if n not in files)),
        "changed: " + ", ".join(n for n in others if n in sums and _sha(files[n]) != sums[n]),
    ]
    detail = [d for d in detail if d and not d.endswith(": ")]
    return not detail, "; ".join(detail) or f"{len(sums)} files match SHA256SUMS"


def _parse_manifest(raw: bytes | None) -> tuple[dict[str, Any] | None, str]:
    if raw is None:
        return None, "manifest.json is missing"
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        return None, "manifest.json is not a JSON object"
    if _canonical(parsed).encode("utf-8") != raw:
        return None, "manifest.json is not in canonical form"
    if parsed.get("package_version") not in PACKAGE_VERSIONS:
        return None, "unknown package version"
    return parsed, f"canonical, {parsed['package_version']}"


def _check_payload(files: dict[str, bytes], manifest: dict[str, Any]) -> _Check:
    listed = manifest.get("files")
    wrong: list[str] = []
    if not isinstance(listed, list):
        wrong.append("files is not a list")
        listed = []
    named: set[str] = set()
    for f in listed:
        path = f.get("path") if isinstance(f, dict) else None
        if not isinstance(path, str) or path in named:
            wrong.append("malformed or repeated file entry")
            continue
        named.add(path)
        data = files.get(path)
        if data is None:
            wrong.append(f"missing {path}")
        elif _sha(data) != f.get("sha256") or len(data) != f.get("n_bytes"):
            wrong.append(f"changed {path}")
    extra = sorted(n for n in files if n not in (SUMS, MANIFEST, VIEWER) and n not in named)
    if extra:
        wrong.append("not in the manifest: " + ", ".join(extra))
    n = len(named)
    return not wrong, "; ".join(wrong) or f"{n} original and derivative files match the manifest"


def _check_export(manifest: dict[str, Any]) -> _Check:
    export, want = manifest.get("export"), manifest.get("export_sha256")
    if export is None:
        return want is None, "no embedded export" if want is None else "hash without export"
    ok = _sha(_canonical(export).encode("utf-8")) == want
    return ok, "embedded export matches" if ok else "embedded export changed"


REDACTED_LABEL = "Redacted copy — not the original"


def _redacted_problems(files: dict[str, bytes], it: dict[str, Any], d: dict[str, Any]) -> list[str]:
    where = f"redacted copy {str(d.get('derivative_id'))[:12]}"
    r = d.get("redaction")
    if not isinstance(r, dict):
        return [f"{where}: no redaction record"]
    bad: list[str] = []
    if r.get("label") != REDACTED_LABEL or REDACTED_LABEL not in str(d.get("label")):
        bad.append(f"{where}: not labelled as a redacted copy")
    data = files.get(str(d.get("path")))
    if data is None or _sha(data) != d.get("derivative_sha256"):
        bad.append(f"{where}: bytes do not match")
    orig_sha = (it.get("original") or {}).get("file_sha256")
    if r.get("original_file_sha256") != orig_sha or d.get("derivative_sha256") == orig_sha:
        bad.append(f"{where}: original hash")
    if r.get("passed") is not True or not r.get("approval_audit"):
        bad.append(f"{where}: not a passed, approved copy")
    raw = files.get(str(r.get("sidecar_path")))
    try:
        side = json.loads(raw.decode("utf-8")) if raw is not None else None
    except (UnicodeDecodeError, ValueError):
        side = None
    if raw is None or not isinstance(side, dict) or _canonical(side).encode("utf-8") != raw:
        return [*bad, f"{where}: instructions and report missing or not canonical"]
    report, original = side.get("leakage_report"), side.get("original")
    if (
        not isinstance(report, dict)
        or report.get("report_sha256") != r.get("report_sha256")
        or report.get("passed") is not True
        or report.get("derivative_sha256") != d.get("derivative_sha256")
    ):
        bad.append(f"{where}: leakage report")
    if not isinstance(original, dict) or original.get("file_sha256") != orig_sha:
        bad.append(f"{where}: sidecar original hash")
    if side.get("instructions") is None or side.get("approval_audit") != r.get("approval_audit"):
        bad.append(f"{where}: instructions or approval")
    return bad


def _check_redacted(files: dict[str, bytes], manifest: dict[str, Any]) -> _Check | None:
    """Redacted copies (RP10): each is labelled, matches its hash, carries its instructions,
    passed report and approval, and no original is in the package unless an item opted in."""
    items = [it for it in manifest.get("items") or [] if isinstance(it, dict)]
    copies = [
        (it, d)
        for it in items
        for d in it.get("derivatives") or []
        if isinstance(d, dict) and d.get("kind") == "redacted"
    ]
    if not copies:
        return None
    bad = [m for it, d in copies for m in _redacted_problems(files, it, d)]
    opted = {
        (it.get("original") or {}).get("file_id")
        for it in items
        if (it.get("original") or {}).get("status") == "included"
    }
    stray = sorted(
        n for n in files if n.startswith("originals/") and n[10:].split("-", 1)[0] not in opted
    )
    if stray:
        bad.append("original not opted in: " + ", ".join(stray))
    return not bad, "; ".join(bad) or f"{len(copies)} redacted copies match their reports"


def _ref_id(ref: Any) -> str:
    """RP01 `ArtifactRef.artifact_id()`: the digest of the ref's canonical JSON."""
    return _sha(_canonical(ref).encode())[:32]


def replay_citations(
    files: dict[str, bytes], manifest: dict[str, Any], cited: Any
) -> list[dict[str, Any]]:
    """Each citation replayed against the package (module docstring)."""
    raw_items = manifest.get("items")
    items: list[Any] = raw_items if isinstance(raw_items, list) else []
    by_id = {it.get("artifact_id"): it for it in items if isinstance(it, dict)}
    out: list[dict[str, Any]] = []
    for i, ref in enumerate(cited if isinstance(cited, list) else [cited]):
        row: dict[str, Any] = {"index": i, "status": "unavailable"}
        out.append(row)
        if not isinstance(ref, dict) or not isinstance(ref.get("locator"), dict):
            row["reason"] = "ref_malformed"
            continue
        aid = _ref_id(ref)
        row["artifact_id"] = aid
        it = by_id.get(aid)
        if it is None or _canonical(it.get("ref")) != _canonical(ref):
            row["reason"] = "not_in_package"
            continue
        row["item_index"] = it.get("index")
        if it.get("status") != "available":
            row["reason"] = "item_unavailable"
            row["item_reason"] = it.get("reason")
            continue
        raw_orig = it.get("original")
        orig: dict[str, Any] = raw_orig if isinstance(raw_orig, dict) else {}
        path = orig.get("path")
        data = files.get(path) if orig.get("status") == "included" and path else None
        if data is None:
            row["reason"] = "original_not_included"
            continue
        if _sha(data) != ref.get("file_sha256"):
            row["reason"] = "original_changed"
            continue
        row.update(
            status="replayed",
            file_id=ref.get("file_id"),
            file_sha256=ref.get("file_sha256"),
            parse_revision=ref.get("parse_revision"),
            locator=ref.get("locator"),
            original_path=path,
            export_index=it.get("export_index"),
        )
    return out


def verify_files(
    files: dict[str, bytes],
    problems: list[str],
    expect: str | None,
    citations: Any = None,
) -> dict[str, Any]:
    """Every check over a package's files (name -> bytes)."""
    checks: list[dict[str, Any]] = []

    def check(name: str, result: _Check) -> None:
        checks.append({"name": name, "ok": result[0], "detail": result[1]})

    check("paths", (not problems, "; ".join(problems) or "only safe relative paths"))
    check("checksums", _check_sums(files))
    raw = files.get(MANIFEST)
    manifest, detail = _parse_manifest(raw)
    check("manifest", (manifest is not None, detail))
    if VIEWER not in files:
        check("viewer", (False, "viewer.html is missing"))
    if manifest is not None:
        check("payload", _check_payload(files, manifest))
        check("export", _check_export(manifest))
        redacted = _check_redacted(files, manifest)
        if redacted is not None:
            check("redacted", redacted)
    manifest_sha = _sha(raw) if raw is not None else None
    if expect is not None:
        ok = manifest_sha == expect.lower()
        detail = (
            "manifest is the recorded one"
            if ok
            else "manifest is not the one recorded in the case history"
        )
        check("recorded", (ok, detail))
    replayed: list[dict[str, Any]] | None = None
    if citations is not None:
        replayed = replay_citations(files, manifest or {}, citations)
        n = sum(r["status"] == "replayed" for r in replayed)
        check(
            "citations", (bool(replayed) and n == len(replayed), f"{n} of {len(replayed)} replayed")
        )
    result: dict[str, Any] = {
        "ok": all(c["ok"] for c in checks),
        "manifest_sha256": manifest_sha,
        "checks": checks,
    }
    if replayed is not None:
        result["citations"] = replayed
    return result


def verify(path: Path, expect: str | None = None, citations: Any = None) -> dict[str, Any]:
    r = read_package(path)
    return verify_files(r.files, r.problems, expect, citations)


def _extract(path: Path, dest: Path) -> None:
    r = read_package(path)
    if dest.exists() and any(dest.iterdir()):
        raise SystemExit("extract: the folder is not empty")
    for name, data in sorted(r.files.items()):
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="exhibit_verify", description="Verify an exhibit package offline."
    )
    ap.add_argument("package", type=Path)
    ap.add_argument("--expect-manifest-sha256", dest="expect")
    ap.add_argument("--extract", type=Path)
    ap.add_argument("--citations", type=Path, help="a JSON list of cited refs to replay")
    a = ap.parse_args(argv)
    cited = None
    if a.citations is not None:
        try:
            cited = json.loads(a.citations.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SystemExit("citations: expected a readable JSON list") from None
    result = verify(a.package, a.expect, cited)
    print(json.dumps(result, indent=1, sort_keys=True))
    if result["ok"] and a.extract is not None:
        _extract(a.package, a.extract)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
