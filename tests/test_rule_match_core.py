"""Gap 13 core: the bounded Sigma subset, the log schema reader, the pinned YARA engine and the
profile format (synthetic rules and records only)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import pytest
from pydantic import ValidationError
from ryuzaki_core.rule_match import sigma, yara_scan
from ryuzaki_core.rule_match.profile import LIMIT_CEILINGS, ProfileError, parse_profile
from ryuzaki_core.rule_match.run import Target, run_profile
from ryuzaki_core.schemas.rule_match import MatchCitation, RuleCandidate, RuleInfo

LS = {"product": "windows", "category": "process_creation"}
UUID = "0b5c2f1e-2222-4a6b-9c0d-000000000001"


def _rule(detection: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return {"title": "Synthetic", "id": UUID, "logsource": LS, "detection": detection, **kw}


def _rec(**kw: Any) -> dict[str, Any]:
    return {"EventID": 1, "UtcTime": "2026-01-01 00:00:00", **kw}


@pytest.mark.parametrize(
    "pattern,text,want",
    [
        ("abc", "ABC", True),
        ("a*c", "abbbc", True),
        ("a?c", "abc", True),
        ("a?c", "ac", False),
        ("*x*y*z*", "a" * 5000 + "xyz", True),
        ("*x*y*z*q", "x" * 3000 + "y" * 3000, False),
        (r"a\*c", "a*c", True),
        (r"a\*c", "abc", False),
    ],
)
def test_wildcards(pattern: str, text: str, want: bool) -> None:
    r = sigma.compile_rule(_rule({"s": {"CommandLine": pattern}, "condition": "s"}))
    assert (r.evaluate(_rec(CommandLine=text)) is not None) is want


def test_modifiers_values_and_case() -> None:
    def holds(det: dict[str, Any], **rec: Any) -> bool:
        r = sigma.compile_rule(_rule({"s": det, "condition": "s"}))
        return r.evaluate(_rec(**rec)) is not None

    assert holds({"Image|endswith": "\\x.exe"}, Image="C:\\A\\X.EXE")
    assert not holds({"Image|endswith|cased": "\\x.exe"}, Image="C:\\A\\X.EXE")
    assert holds({"CommandLine|contains|all": ["a", "b"]}, CommandLine="xbxa")
    assert not holds({"CommandLine|contains|all": ["a", "q"]}, CommandLine="xbxa")
    assert holds({"ProcessId": 42}, ProcessId=42)
    assert holds({"ProcessId": 42}, ProcessId="42")
    assert holds({"User": None}, Image="x")
    assert not holds({"User": None}, User="u")
    assert not holds({"User": "u"})  # absent field never matches a value


@pytest.mark.parametrize(
    "detection,code",
    [
        ({"s": {"CommandLine|re": "x"}, "condition": "s"}, "unsupported_modifier"),
        ({"s": {"CommandLine|base64": "x"}, "condition": "s"}, "unsupported_modifier"),
        ({"s": {"Nope": "x"}, "condition": "s"}, "unknown_field"),
        ({"s": ["kw"], "condition": "s"}, "keywords"),
        ({"s": {"Image": "x"}, "condition": "s | count() > 1"}, "unsupported_condition"),
        ({"s": {"Image": "x"}, "condition": "t"}, "unknown_selection"),
        ({"s": {"Image": "x"}, "condition": "1 of t*"}, "unknown_selection"),
        ({"s": {"Image": "x"}, "condition": "s and"}, "unsupported_condition"),
        ({"s": {"Image": "x"}, "condition": "(" * 40 + "s" + ")" * 40}, "too_complex"),
        ({"s": {"Image": "x"}, "timeframe": "5m", "condition": "s"}, "unsupported_condition"),
        ({"s": {"Image": {"a": 1}}, "condition": "s"}, "unsupported_value"),
    ],
)
def test_refusals(detection: dict[str, Any], code: str) -> None:
    with pytest.raises(sigma.SigmaRefused) as e:
        sigma.compile_rule(_rule(detection))
    assert e.value.code == code


def test_header_refusals() -> None:
    det = {"s": {"Image": "x"}, "condition": "s"}
    for raw, code in [
        ({"title": "t", "logsource": LS, "detection": det}, "missing_id"),
        ({**_rule(det), "id": "not-a-uuid"}, "invalid_id"),
        ({**_rule(det), "status": "unsupported"}, "declared_unsupported"),
        ({**_rule(det), "status": "weird"}, "invalid_status"),
        ({**_rule(det), "logsource": {"product": "linux"}}, "logsource_mismatch"),
    ]:
        with pytest.raises(sigma.SigmaRefused) as e:
            sigma.compile_rule(raw)
        assert e.value.code == code


def test_conditions() -> None:
    det = {
        "sel_a": {"Image": "a"},
        "sel_b": {"Image": "b"},
        "f": {"User": "x"},
        "condition": "(1 of sel_* and not f) or all of them",
    }
    r = sigma.compile_rule(_rule(det))
    assert r.evaluate(_rec(Image="a")) == ("sel_a",)
    assert r.evaluate(_rec(Image="a", User="x")) is None
    assert r.fields_of(("sel_a", "f")) == ("Image", "User")


def test_log_reader_formats_and_limits() -> None:
    good = json.dumps(_rec(Image="a")).encode()
    recs = sigma.read_log(b"\n" + good + b"\r\n" + good, max_records=10, max_line_bytes=1000)
    assert [(r.line, r.byte_offset, r.byte_length) for r in recs] == [
        (2, 1, len(good)),
        (3, len(good) + 3, len(good)),
    ]
    for data, reason, line in [
        (b"\xff\xfe", "not_utf8", None),
        (b"\nnot json", "malformed_record", 2),
        (b"[1]", "malformed_record", 1),
        (json.dumps({**_rec(), "Image": {"x": 1}}).encode(), "nested_value", 1),
        (json.dumps({**_rec(), "Other": 1}).encode(), "unknown_field", 1),
        (json.dumps({"Image": "a"}).encode(), "missing_required_field", 1),
        (b"\n\n", "no_records", None),
        (good + b"\n" + good, "records", 2),
    ]:
        with pytest.raises(sigma.LogRefused) as e:
            sigma.read_log(data, max_records=1, max_line_bytes=1000)
        assert (e.value.reason, e.value.line) == (reason, line)
    with pytest.raises(sigma.LogRefused) as e:
        sigma.read_log(good, max_records=10, max_line_bytes=10)
    assert e.value.reason == "line_bytes"


def _profile(engine: str, rules: list[Any], **extra: Any) -> bytes:
    import yaml

    doc: dict[str, Any] = {"format": "ryuzaki-rule-profile-v1", "name": "Synthetic", "version": "1"}
    doc |= {"engine": engine, "rules": rules, **extra}
    if engine == "sigma":
        doc["log_schema"] = "ryuzaki-process-jsonl-v1"

    class NoAliases(yaml.SafeDumper):
        def ignore_aliases(self, data: Any) -> bool:
            return True

    return yaml.dump(doc, Dumper=NoAliases).encode()


def test_profile_structure_refusals() -> None:
    for data, code in [
        (b"a: &x [1]\nb: *x\n", "invalid_profile"),
        (b"- 1\n", "invalid_profile"),
        (b"format: other\n", "unsupported_profile"),
        (b"\xff", "invalid_profile"),
        (_profile("yara", []), "invalid_profile"),
        (_profile("sigma", [{}], limits={"max_records": 0}), "invalid_limits"),
        (_profile("sigma", [{}], limits={"bogus": 1}), "invalid_limits"),
        (_profile("sigma", [{}], extra_key=1), "invalid_profile"),
    ]:
        with pytest.raises(ProfileError) as e:
            parse_profile(data)
        assert e.value.code == code


def test_duplicate_ids_are_refused() -> None:
    det = {"s": {"Image": "x"}, "condition": "s"}
    p = parse_profile(_profile("sigma", [_rule(det), _rule(det)]))
    assert [r.info.refusal for r in p.rules] == [None, "duplicate_id"]
    y = "rule same { condition: true }"
    p = parse_profile(_profile("yara", [y, y]))
    assert [r.info.refusal for r in p.rules] == [None, "duplicate_id"]


def test_yara_is_pinned_and_sandboxed() -> None:
    info = yara_scan.engine_info()
    assert (info.name, info.version) == ("yara-python", yara_scan.YARA_PINNED_VERSION)
    for src, code in [
        ('include "/etc/passwd"\nrule a { condition: true }', "include"),
        ('import "console"\nrule a { condition: true }', "module_import"),
        ("rule a {", "syntax_error"),
        ("x" * 20_000, "rule_too_long"),
        ('rule a { meta: status = "unsupported" condition: true }', "declared_unsupported"),
        (42, "syntax_error"),
    ]:
        with pytest.raises(yara_scan.YaraRefused) as e:
            yara_scan.check_rule(src)
        assert e.value.code == code


def test_yara_offsets_cap_and_condition_only() -> None:
    rules = [
        'rule m { strings: $a = "ab" condition: $a }',
        "rule tiny { condition: filesize < 10 }",
    ]
    p = parse_profile(_profile("yara", rules, limits={"max_citations": 2}))
    data = b"abxabxab"
    out = run_profile(p, "0" * 64, [Target("E1", hashlib.sha256(data).hexdigest(), 8, data)])
    by_rule = {c.rule_id: c for c in out.candidates}
    m = by_rule["m"]
    assert m.n_hits == 3 and m.citations_truncated
    assert [(c.byte_offset, c.byte_length) for c in m.citations] == [(0, 2), (3, 2)]
    assert by_rule["tiny"].n_hits == 0 and by_rule["tiny"].citations == ()


def test_evaluation_budget_and_total_bytes() -> None:
    det = {"s": {"Image": "x"}, "condition": "s"}
    p = parse_profile(
        _profile("sigma", [_rule(det)], limits={"max_evaluations": 1, "max_total_bytes": 200})
    )
    line = json.dumps(_rec(Image="x")).encode()
    data = line + b"\n" + line
    sha = hashlib.sha256(data).hexdigest()
    out = run_profile(p, "0" * 64, [Target("E1", sha, len(data), data)] * 1)
    assert (out.targets[0].status, out.targets[0].reason) == ("resource_limit", "evaluations")
    big = b" " * 150
    out = run_profile(
        p,
        "0" * 64,
        [Target("E1", sha, len(big), big), Target("E2", sha, len(big), big)],
    )
    assert out.targets[1].reason == "total_bytes"
    assert LIMIT_CEILINGS.max_targets == 20


def test_contract_validators() -> None:
    with pytest.raises(ValidationError):
        RuleInfo(ordinal=0, rule_sha256="0" * 64, load_status="refused")
    with pytest.raises(ValidationError):
        MatchCitation(kind="record", byte_offset=0, byte_length=1)
    with pytest.raises(ValidationError):
        MatchCitation(kind="string", byte_offset=0, byte_length=1, string_id="$a", fields=("x",))
    with pytest.raises(ValidationError):
        RuleCandidate(
            candidate_id="0" * 32,
            rule_ordinal=0,
            rule_id="a",
            rule_sha256="0" * 64,
            file_id="E1",
            file_sha256="0" * 64,
            n_hits=3,
            citations=(),
            citations_truncated=False,
        )
