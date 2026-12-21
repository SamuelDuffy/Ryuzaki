"""Offline verification of an issued examiner report (FF12).

    python -m ryuzaki_api.report_verify REPORT [--expect-package-sha256 HEX]
                                               [--expect-report-sha256 HEX] [--extract DIR]

REPORT is the report ZIP or a folder it was extracted into. Like `exhibit_verify` (which this
module calls for the embedded exhibit package), it needs no server, no network and nothing
outside the Python standard library: copy both files out and run this one. It checks that:

1. the report holds only safe relative paths (no absolute path, `..`, link or duplicate);
2. `SHA256SUMS` lists every other file exactly once, each with that SHA-256;
3. `report.json` is canonical JSON of a known version, and `report.html` and
   `citations.json` are present;
4. `citations.json` is exactly the cited refs of `report.json`, in record order;
5. `exhibit/` is a valid RP09 exhibit package (every `exhibit_verify` check) whose manifest is
   the one `report.json` names, and each record is that package's item with the same ref;
6. every citation follows offline: replayed to its original in the package, or not replayed
   for the reason the report itself declares (the original was not ticked, or the record did
   not resolve when the report was issued). Any other outcome (a changed or missing original,
   a ref not in the package) fails;
7. with `--expect-package-sha256` (the ZIP only) or `--expect-report-sha256`, the report is
   the one recorded in the case history (`examiner_report_issued`). Without them, a report
   rewritten consistently can't be told from the original: the hashes are not a signature.

It prints one JSON object (`ok`, `report_sha256`, `package_sha256`, `checks`, `citations`) and
exits 0 when every check passes, 1 otherwise. `--extract DIR` writes the files into an empty
DIR after a passing check.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:  # in the package, or copied out beside exhibit_verify.py
    from . import exhibit_verify as ev
except ImportError:  # pragma: no cover - the copied-out form
    import exhibit_verify as ev  # type: ignore[import-not-found,no-redef]

REPORT = "report.json"
HTML = "report.html"
CITATIONS = "citations.json"
EXHIBIT = "exhibit/"
REPORT_VERSIONS = ("examiner-report-v1",)

_Check = tuple[bool, str]


def _parse_report(raw: bytes | None) -> tuple[dict[str, Any] | None, str]:
    if raw is None:
        return None, "report.json is missing"
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        return None, "report.json is not a JSON object"
    if ev._canonical(parsed).encode("utf-8") != raw:
        return None, "report.json is not in canonical form"
    if parsed.get("schema_version") not in REPORT_VERSIONS:
        return None, "unknown report version"
    return parsed, f"canonical, {parsed['schema_version']}"


def _records(report: dict[str, Any]) -> list[dict[str, Any]]:
    raw = report.get("records")
    return [r for r in raw if isinstance(r, dict)] if isinstance(raw, list) else []


def _check_citations_file(files: dict[str, bytes], report: dict[str, Any]) -> _Check:
    raw = files.get(CITATIONS)
    if raw is None:
        return False, "citations.json is missing"
    try:
        cited = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return False, "citations.json is not JSON"
    want = [r.get("ref") for r in _records(report)]
    if not isinstance(cited, list) or ev._canonical(cited) != ev._canonical(want):
        return False, "citations.json is not the report's cited refs"
    return True, f"{len(want)} cited refs, in record order"


def _check_link(
    report: dict[str, Any], manifest: dict[str, Any] | None, msha: str | None
) -> _Check:
    link = report.get("exhibit")
    want = link.get("manifest_sha256") if isinstance(link, dict) else None
    if manifest is None or msha is None:
        return False, "the exhibit package has no readable manifest"
    if want != msha:
        return False, "the exhibit manifest is not the one the report names"
    items = manifest.get("items")
    by_index = (
        {it.get("index"): it for it in items if isinstance(it, dict)}
        if isinstance(items, list)
        else {}
    )
    wrong = [
        str(r.get("index"))
        for r in _records(report)
        if ev._canonical((by_index.get(r.get("index")) or {}).get("ref"))
        != ev._canonical(r.get("ref"))
    ]
    if wrong:
        return False, "records not in the package as cited: " + ", ".join(wrong)
    return True, f"manifest {msha[:12]} named by the report; {len(_records(report))} records match"


def _expected_reason(rec: dict[str, Any]) -> str | None:
    """Why the report itself says a citation does not replay (None: it must replay)."""
    if rec.get("status") != "available":
        return "item_unavailable"
    original = rec.get("original")
    if not isinstance(original, dict) or original.get("status") != "included":
        return "original_not_included"
    return None


def _follow(report: dict[str, Any], replayed: list[dict[str, Any]]) -> _Check:
    recs = _records(report)
    bad: list[str] = []
    n_replayed = 0
    for rec, row in zip(recs, replayed, strict=False):
        want = _expected_reason(rec)
        got = None if row.get("status") == "replayed" else row.get("reason")
        n_replayed += got is None
        if got != want:
            bad.append(
                f"record {rec.get('index')}: {got or 'replayed'}, expected {want or 'replayed'}"
            )
    if len(replayed) != len(recs):
        bad.append("citation count differs")
    if bad:
        return False, "; ".join(bad)
    return True, (
        f"{n_replayed} of {len(recs)} citations replay to their original; the rest are "
        "declared not included or unavailable"
    )


def verify_files(
    files: dict[str, bytes],
    problems: list[str],
    expect_report: str | None = None,
    expect_package: tuple[str | None, str | None] | None = None,
) -> dict[str, Any]:
    """Every check over a report's files (name -> bytes). `expect_package` is (wanted, actual)
    SHA-256 of the ZIP, when it was read from one."""
    checks: list[dict[str, Any]] = []

    def check(name: str, result: _Check) -> None:
        checks.append({"name": name, "ok": result[0], "detail": result[1]})

    check("paths", (not problems, "; ".join(problems) or "only safe relative paths"))
    check("checksums", ev._check_sums(files))
    raw = files.get(REPORT)
    report, detail = _parse_report(raw)
    check("report", (report is not None, detail))
    if HTML not in files:
        check("printable", (False, "report.html is missing"))
    exhibit = {n[len(EXHIBIT) :]: b for n, b in files.items() if n.startswith(EXHIBIT)}
    replayed: list[dict[str, Any]] = []
    if report is not None:
        check("citations_file", _check_citations_file(files, report))
        manifest_raw = exhibit.get(ev.MANIFEST)
        msha = ev._sha(manifest_raw) if manifest_raw is not None else None
        cited = [r.get("ref") for r in _records(report)]
        inner = ev.verify_files(exhibit, [], msha, cited)
        bad = [f"{c['name']}: {c['detail']}" for c in inner["checks"] if not c["ok"]]
        bad = [b for b in bad if not b.startswith("citations:")]
        check("exhibit", (not bad, "; ".join(bad) or "every exhibit_verify check passes"))
        manifest, _ = ev._parse_manifest(manifest_raw)
        check("exhibit_link", _check_link(report, manifest, msha))
        replayed = list(inner.get("citations") or [])
        check("citations", _follow(report, replayed))
    report_sha = ev._sha(raw) if raw is not None else None
    if expect_report is not None:
        ok = report_sha == expect_report.lower()
        check(
            "recorded_report",
            (
                ok,
                "report.json is the recorded one" if ok else "report.json is not the recorded one",
            ),
        )
    package_sha: str | None = None
    if expect_package is not None:
        want, package_sha = expect_package
        if want is not None:
            ok = package_sha is not None and package_sha == want.lower()
            check(
                "recorded_package",
                (ok, "the ZIP is the recorded one" if ok else "the ZIP is not the recorded one"),
            )
    return {
        "ok": all(c["ok"] for c in checks),
        "report_sha256": report_sha,
        "package_sha256": package_sha,
        "checks": checks,
        "citations": replayed,
    }


def verify(
    path: Path, expect_report: str | None = None, expect_package: str | None = None
) -> dict[str, Any]:
    r = ev.read_package(path)
    actual = None if path.is_dir() else ev._sha(path.read_bytes())
    return verify_files(r.files, r.problems, expect_report, (expect_package, actual))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="report_verify", description="Verify an issued examiner report offline."
    )
    ap.add_argument("report", type=Path)
    ap.add_argument("--expect-package-sha256", dest="expect_package")
    ap.add_argument("--expect-report-sha256", dest="expect_report")
    ap.add_argument("--extract", type=Path)
    a = ap.parse_args(argv)
    if a.expect_package is not None and a.report.is_dir():
        raise SystemExit("--expect-package-sha256 needs the ZIP; use --expect-report-sha256")
    result = verify(a.report, a.expect_report, a.expect_package)
    print(json.dumps(result, indent=1, sort_keys=True))
    if result["ok"] and a.extract is not None:
        ev._extract(a.report, a.extract)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
