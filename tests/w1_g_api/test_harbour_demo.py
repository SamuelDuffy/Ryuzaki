"""Harbour Dispatch demonstration case: every implemented case module on one synthetic case.

The case is made by `scripts/seed_demo_case.py` (the same code path as the live demo) from
tests/fixtures/synthetic_only/harbour_demo, which `scripts/make_harbour_demo.py` generates. Each
check compares an API result with the generator's ground truth (`expected.json`, or the fixture
files read directly), and no demo message text may appear in any payload or log. Synthetic only.
"""

from __future__ import annotations

import importlib.util
import itertools
import json
import logging
from collections import Counter
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.settings import Settings
from textstyle_core.schemas import AnalysisResult
from textstyle_core.schemas.style_change import StyleChangeResult

from .conftest import FakeClock

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "tests" / "fixtures" / "synthetic_only" / "harbour_demo"
EXP: dict[str, Any] = json.loads((DEMO / "expected.json").read_text(encoding="utf-8"))
NY = "America/New_York"


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _demo_texts() -> list[str]:
    """Every demo message text, read from the fixture files (never from the API)."""
    texts: list[str] = []
    for fid in ("E1", "E6"):
        doc = json.loads((DEMO / EXP["exhibits"][fid]["filename"]).read_text(encoding="utf-8"))
        texts += [m["content"] for m in doc["messages"]]
    doc = json.loads((DEMO / EXP["exhibits"]["E2"]["filename"]).read_text(encoding="utf-8"))
    texts += [m["text"] for m in doc["messages"]]
    mbox = (DEMO / EXP["exhibits"]["E3"]["filename"]).read_text(encoding="utf-8")
    heads = ("From ", "To: ", "Subject: ", "Message-ID: ", "Date: ", "In-Reply-To: ")
    texts += [ln for ln in mbox.splitlines() if ln and not ln.startswith((*heads, "From: "))]
    wa = (DEMO / EXP["exhibits"]["E4"]["filename"]).read_text(encoding="utf-8")
    texts += [ln.split(": ", 1)[1] for ln in wa.splitlines() if " - " in ln and ": " in ln]
    csv_lines = (DEMO / EXP["exhibits"]["E5"]["filename"]).read_text(encoding="utf-8").splitlines()
    texts += [ln.split(",", 3)[3].strip('"') for ln in csv_lines[1:]]
    return sorted({t for t in texts if len(t) > 20})


TEXTS = _demo_texts()


@pytest.fixture
def cc(
    make_client: Callable[..., TestClient],
    tmp_path: Path,
    clock: FakeClock,
    caplog: pytest.LogCaptureFixture,
) -> Iterator[TestClient]:
    """The app client. Every response except an explicit message view is recorded, and after
    the test no demo message text may be in any of them or in the logs."""
    c = make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))
    seen: list[str] = []
    request = c.request

    def recording(method: str, url: Any, *args: Any, **kwargs: Any) -> Any:
        r = request(method, url, *args, **kwargs)
        if not str(url).endswith("/message-view"):
            seen.append(r.text)
        return r

    c.request = recording  # type: ignore[method-assign]
    caplog.set_level(logging.DEBUG)
    yield c
    assert seen, "the test made no recorded calls"
    blob = "\n".join(seen)
    assert not [t for t in TEXTS if t in blob], "message text in an API payload"
    assert not [t for t in TEXTS if t in caplog.text], "message text in the logs"


@pytest.fixture
def case_id(cc: TestClient) -> str:
    return str(_load("seed_demo_case").seed_case(cc))


def _get(c: TestClient, path: str, **params: Any) -> dict[str, Any]:
    r = c.get(path, params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _events(c: TestClient, case_id: str, **params: Any) -> list[dict[str, Any]]:
    """Every evidence event of a selection, page by page."""
    out: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        q = {**params, "limit": 200} | ({"cursor": cursor} if cursor else {})
        page = _get(c, f"/v1/cases/{case_id}/evidence/events", **q)
        out += page["events"]
        cursor = page["next_cursor"]
        if cursor is None:
            assert page["n_events_in_scope"] == len(out)
            return out


def _paged(c: TestClient, url: str, key: str, **params: Any) -> list[Any]:
    out: list[Any] = []
    cursor: str | None = None
    while True:
        q = {**params, "limit": 50} | ({"cursor": cursor} if cursor else {})
        page = _get(c, url, **q)
        out += page[key]
        cursor = page["next_cursor"]
        if cursor is None:
            return out


def _utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _account(events: list[dict[str, Any]], file_id: str, label: str) -> str:
    ref: str = next(
        e["account"]["account_ref"]
        for e in events
        if e["ref"]["file_id"] == file_id and e["account_label"] == label
    )
    return ref


def test_generator_reproduces_the_committed_demo_fixture() -> None:
    assert len(TEXTS) > 300  # the no-text scan below has real texts to look for
    built = _load("make_harbour_demo").build()
    assert sorted(built) == sorted(p.name for p in DEMO.iterdir())
    for name, data in built.items():
        assert (DEMO / name).read_bytes() == data, f"regenerate the fixture ({name})"


def test_import_matches_the_generator_ground_truth(cc: TestClient, case_id: str) -> None:
    events = _events(cc, case_id)
    by_file = Counter(e["ref"]["file_id"] for e in events)
    assert by_file == {
        "E1": EXP["d1"]["n_events"],
        "E2": EXP["d2"]["n_events"],
        "E3": EXP["d3"]["n_events"],
        "E4": EXP["d4"]["n_events"],
        "E5": EXP["d5"]["n_events"],
        "E6": EXP["stream"]["n_account_messages"] + 10,
    }
    importers = {e["ref"]["file_id"]: e["importer"] for e in events}
    assert importers == {
        k: v["importer"] if k != "E4" else "whatsapp" for k, v in EXP["exhibits"].items()
    }
    labels = {
        k: Counter(e["account_label"] for e in events if e["ref"]["file_id"] == k) for k in by_file
    }
    assert labels["E1"] == EXP["d1"]["by_account"] and labels["E2"] == EXP["d2"]["by_account"]
    assert labels["E3"] == EXP["d3"]["by_account"] and labels["E4"] == EXP["d4"]["by_account"]
    assert labels["E5"] == EXP["d5"]["by_account"]
    assert labels["E6"]["dispatch-lead"] == EXP["stream"]["n_account_messages"]
    # Every enough-messages account has the volume descriptive features need.
    assert min(n for k in ("E1", "E2", "E4") for n in labels[k].values()) >= 16
    assert min(labels["E1"].values()) >= 25 and labels["E6"]["dispatch-lead"] >= 190

    status = Counter((e["ref"]["file_id"], e["timestamp"]["status"]) for e in events)
    d1, d5 = EXP["d1"], EXP["d5"]
    assert (status["E1", "explicit"], status["E1", "assumed"], status["E1", "unknown"]) == (
        d1["n_explicit"],
        d1["n_assumed"],
        d1["n_missing"] + d1["n_unreadable"],
    )
    assert status["E2", "assumed"] == EXP["d2"]["n_events"] and status["E4", "assumed"] == 48
    assert status["E3", "unknown"] == EXP["d3"]["n_missing_time"]
    assert (status["E5", "explicit"], status["E5", "assumed"]) == (
        d5["n_explicit"],
        d5["n_assumed"],
    )
    assert status["E5", "unknown"] == d5["n_missing"] + d5["n_unreadable"]
    reasons = Counter(
        e["timestamp"]["reason"] for e in events if e["timestamp"]["status"] == "unknown"
    )
    assert reasons == {"absent": 2 + 1 + d5["n_missing"], "unreadable": 1 + d5["n_unreadable"]}

    replies = Counter(
        (e["ref"]["file_id"], e["reply"]["status"]) for e in events if e["reply"] is not None
    )
    assert {s: n for (f, s), n in replies.items() if f == "E1"} == d1["replies"]
    assert {s: n for (f, s), n in replies.items() if f == "E3"} == EXP["d3"]["replies"]
    assert replies["E2", "resolved"] == EXP["d2"]["n_replies"]
    ambiguous = next(e for e in events if e["reply"] and e["reply"]["status"] == "ambiguous")
    assert ambiguous["reply"]["n_candidates"] == 2 and ambiguous["reply"]["target"] is None
    # Media placeholders stay events but are excluded from scoring.
    excluded = [
        (e["ref"]["file_id"], e["text"]["exclusion_reason"])
        for e in events
        if not e["text"]["eligible"]
    ]
    assert sorted(excluded) == [("E5", "media"), ("E6", "media")]


def test_reuse_ground_truth_is_in_the_exhibits() -> None:
    """The planted passages are in the exhibit files as the ground truth says."""
    gen = _load("make_harbour_demo")
    raw = {
        k: (DEMO / v["filename"]).read_text(encoding="utf-8") for k, v in EXP["exhibits"].items()
    }
    for pid, places in EXP["reuse"]["passages"].items():
        exact, edited = gen.PASSAGES[pid], gen.EDITED.get(pid)
        for fid in {p[0] for p in places}:
            want = Counter(kind for f, _, kind in places if f == fid)
            assert raw[fid].count(exact) == want["exact"], (pid, fid)
            if edited is not None:
                assert raw[fid].count(edited) == want["edited"], (pid, fid)
    shared = [
        sum(1 for f in {p[0] for p in places}) for places in EXP["reuse"]["passages"].values()
    ]
    assert min(shared) >= 3  # each passage appears in at least three exhibits


def _pair_key(p: dict[str, Any]) -> str:
    """A pair's identity across runs: both refs and spans, class and edits (group ids are
    per-run)."""
    keep = {
        k: p[k] for k in ("pair_id", "match_class", "extent", "n_token_edits", "longest_exact_run")
    }
    sides = [{k: p[s][k] for k in ("ref", "span")} for s in ("left", "right")]
    return json.dumps([keep, sides], sort_keys=True)


def _ref_key(ref: dict[str, Any]) -> tuple[str, int]:
    return ref["file_id"], ref["row_index"]


def test_reuse_finds_each_planted_passage_from_one_occurrence(cc: TestClient, case_id: str) -> None:
    """ "Find matches for this message": anchored on any one occurrence of a planted passage,
    the search reaches every other occurrence, and its pairs are a subset of the full search
    over the same scope and snapshot. The scope is the passage's accounts, so the full list is
    not truncated and the subset check is exact."""
    gen = _load("make_harbour_demo")
    url = f"/v1/cases/{case_id}/reuse"
    events = _events(cc, case_id)
    labels = {_ref_key(e["ref"]): e["account_label"] for e in events}
    for pid, places in EXP["reuse"]["passages"].items():
        scope = {"account_ref": sorted({_account(events, f, a) for f, a, _ in places})}
        full = _get(cc, url, **scope)
        snapshot_id = full["snapshot"]["snapshot_id"]
        assert full["result"]["status"] == "ready" and not full["result"]["payload"]["truncated"]
        full_pairs = full["result"]["payload"]["pairs"]
        full_keys = {_pair_key(p) for p in full_pairs}
        refs = {_ref_key(p[s]["ref"]): p[s]["ref"] for p in full_pairs for s in ("left", "right")}
        # The test reads matched texts through the audited view only to locate the passage.
        view = f"/v1/cases/{case_id}/evidence/message-view"
        texts = {k: cc.post(view, json={"ref": r}).json()["text"] for k, r in refs.items()}
        variants = [gen.PASSAGES[pid], *([gen.EDITED[pid]] if pid in gen.EDITED else [])]
        occs = sorted(k for k, t in texts.items() if any(v in t for v in variants))
        assert sorted((k[0], labels[k]) for k in occs) == sorted((f, a) for f, a, _ in places)
        for anchor in occs:
            q = {**scope, "anchor_file_id": anchor[0], "anchor_row_index": anchor[1]}
            body = _get(cc, url, **q, snapshot_id=snapshot_id)
            payload = body["result"]["payload"]
            assert body["snapshot"]["snapshot_id"] == snapshot_id
            assert body["result"]["observation_class"] == "algorithmic_candidate"
            assert body["result"]["config_sha256"] == full["result"]["config_sha256"]
            assert _ref_key(payload["filters"]["anchor"]) == anchor
            pairs = payload["pairs"]
            assert pairs and not payload["truncated"]
            assert all(anchor in {_ref_key(p[s]["ref"]) for s in ("left", "right")} for p in pairs)
            assert {_pair_key(p) for p in pairs} <= full_keys, (pid, anchor)
            partners = {_ref_key(p[s]["ref"]) for p in pairs for s in ("left", "right")}
            assert set(occs) <= partners, (pid, anchor)


def test_reuse_finds_the_planted_passages(cc: TestClient, case_id: str) -> None:
    """Every planted place of P1-P3 is in a verified reuse pair, linked across its exhibits.

    The scope is each passage's own accounts, so the 500-pair list cap is not reached. The
    pair texts are read back through the audited message view (which the no-text check
    exempts) to tell the planted messages from other repeats in the demo's stock phrases."""
    gen = _load("make_harbour_demo")
    events = _events(cc, case_id)
    place_of = {
        e["account"]["account_ref"]: (e["ref"]["file_id"], e["account_label"]) for e in events
    }
    texts: dict[tuple[str, int], str] = {}

    def text(ref: dict[str, Any]) -> str:
        key = (ref["file_id"], ref["row_index"])
        if key not in texts:
            r = cc.post(f"/v1/cases/{case_id}/evidence/message-view", json={"ref": ref})
            assert r.status_code == 200, r.text
            texts[key] = r.json()["text"]
        return texts[key]

    for pid, places in EXP["reuse"]["passages"].items():
        exact, edited = gen.PASSAGES[pid], gen.EDITED.get(pid)
        accounts = sorted({_account(events, f, label) for f, label, _ in places})
        result = _get(cc, f"/v1/cases/{case_id}/reuse", account_ref=accounts)["result"]
        assert (result["status"], result["observation_class"]) == ("ready", "algorithmic_candidate")
        payload = result["payload"]
        assert payload["n_pairs"] == len(payload["pairs"]), pid  # the list is complete

        def kind(
            occ: dict[str, Any], exact: str = exact, edited: str | None = edited
        ) -> str | None:
            t = text(occ["ref"])
            if exact in t:
                return "exact"
            return "edited" if edited is not None and edited in t else None

        found: set[tuple[str, str, str]] = set()
        linked: dict[tuple[str, int], set[tuple[str, int]]] = {}
        classes: set[tuple[str, str, str]] = set()
        for pair in payload["pairs"]:
            sides = [(pair["left"], kind(pair["left"])), (pair["right"], kind(pair["right"]))]
            if any(k is None for _, k in sides):
                continue  # a repeat of a stock phrase, not this passage
            (lo, lk), (ro, rk) = sides
            a, b = (
                (lo["ref"]["file_id"], lo["ref"]["row_index"]),
                (ro["ref"]["file_id"], ro["ref"]["row_index"]),
            )
            linked.setdefault(a, {a}).add(b)
            linked.setdefault(b, {b}).add(a)
            for occ, k in sides:
                found.add((occ["ref"]["file_id"], place_of[occ["account_ref"]][1], str(k)))
            classes.add((str(lk), str(rk), pair["match_class"]))
        # Every planted place is found, and nothing else is matched as this passage.
        assert found == {tuple(p) for p in places}, pid
        # One connected group spans all the planted messages (and so every exhibit).
        group: set[tuple[str, int]] = set()
        todo = [next(iter(linked))]
        while todo:
            node = todo.pop()
            if node not in group:
                group.add(node)
                todo += linked[node] - group
        assert group == set(linked), pid
        assert {f for f, _ in group} == {f for f, _, _ in places}, pid
        assert len(group) == len(places), pid
        # Verbatim copies are exact matches; an edited copy pairs with the original as a near copy.
        assert ("exact", "exact", "exact") in classes or sum(k == "exact" for *_, k in places) < 2
        if edited is not None:
            assert {c for a, b, c in classes if {a, b} == {"exact", "edited"}} == {"near_copy"}, pid


def _local_counts(fixture_events: list[datetime], fmt: Callable[[datetime], Any]) -> Counter[Any]:
    from zoneinfo import ZoneInfo

    return Counter(fmt(t.astimezone(ZoneInfo(NY))) for t in fixture_events)


def _fixture_times(file_id: str) -> list[datetime]:
    """Explicit (offset) times of a Discord exhibit, read from the fixture file."""
    doc = json.loads((DEMO / EXP["exhibits"][file_id]["filename"]).read_text(encoding="utf-8"))
    out = []
    for m in doc["messages"]:
        if m["author"]["isBot"]:  # the importer skips bot notices
            continue
        try:
            t = datetime.fromisoformat(m["timestamp"])
        except (TypeError, ValueError):
            continue
        if t.utcoffset() is not None:
            out.append(t.astimezone(UTC))
    return out


def _records(c: TestClient, case_id: str, **params: Any) -> list[dict[str, Any]]:
    return _paged(c, f"/v1/cases/{case_id}/timeline/records", "records", **params)


def test_timeline_buckets_follow_local_days_across_the_dst_change(
    cc: TestClient, case_id: str
) -> None:
    body = _get(cc, f"/v1/cases/{case_id}/timeline", granularity="day", tz=NY, file_id=["E1", "E6"])
    result, p = body["result"], body["result"]["payload"]
    AnalysisResult.model_validate(result)
    assert result["status"] == "ready" and result["observation_class"] == "derived_measurement"
    times = _fixture_times("E1") + _fixture_times("E6")
    oracle = _local_counts(times, lambda t: t.date().isoformat())
    got = {b["local_label"]: b["count"] for b in p["buckets"] if b["count"]}
    assert got == dict(oracle)
    sc = p["status_counts"]
    assert sc["n_counted"] == len(times) and sc["n_undated_missing"] == EXP["d1"]["n_missing"]
    assert sc["n_undated_invalid"] == EXP["d1"]["n_unreadable"]
    assert sc["n_assumed_in_range"] == EXP["d1"]["n_assumed"]  # reported, not counted
    # Spring forward: the local day of 2026-03-08 is 23 hours long, the offset changes.
    day = next(b for b in p["buckets"] if b["local_label"] == "2026-03-08")
    assert day["duration_seconds"] == 23 * 3600
    assert (day["utc_offset_start"], day["utc_offset_end"]) == ("-05:00", "-04:00")
    # A bucket's drilldown reproduces its count, and the undated rows are listed.
    scope = {"file_id": ["E1", "E6"], "snapshot_id": result["snapshot_id"]}
    busiest = max(p["buckets"], key=lambda b: b["count"])
    recs = _records(cc, case_id, start=busiest["start_utc"], end=busiest["end_utc"], **scope)
    assert len(recs) == busiest["count"] > 0
    undated = _records(cc, case_id, kind="undated", **scope)
    assert len(undated) == sc["n_undated_missing"] + sc["n_undated_invalid"]
    # Opting in to assumed times counts the zoneless rows too.
    both = _get(cc, f"/v1/cases/{case_id}/timeline", tz=NY, file_id=["E1"], include_assumed=True)
    assert both["result"]["payload"]["status_counts"]["n_counted"] == len(_fixture_times("E1")) + 2


def test_heatmap_matches_the_fixture_by_weekday_and_hour(cc: TestClient, case_id: str) -> None:
    url = f"/v1/cases/{case_id}/timeline/heatmap"
    body = _get(cc, url, file_id=["E1"], tz=NY)
    p = body["result"]["payload"]
    assert body["result"]["observation_class"] == "derived_measurement"
    oracle = _local_counts(_fixture_times("E1"), lambda t: (t.weekday(), t.hour))
    cells = {(c["weekday"], c["hour"]): c["count"] for c in p["cells"] if c["count"]}
    assert cells == dict(oracle) and len(p["cells"]) == 168
    assert p["status_counts"]["n_counted"] == EXP["d1"]["n_explicit"]
    # The desk writes in the early morning and the watch in the evening: visible in the shape.
    events = _events(cc, case_id, file_id=["E1"])
    desk, watch = _account(events, "E1", "harbour-desk"), _account(events, "E1", "quay-watch")

    def share(account: str, in_hours: Callable[[int], bool]) -> float:
        cells = _get(cc, url, account_ref=[account], tz=NY)["result"]["payload"]["cells"]
        mine = sum(int(c["count"]) for c in cells if in_hours(c["hour"]))
        return mine / sum(int(c["count"]) for c in cells)

    assert share(desk, lambda h: 6 <= h < 10) > 0.5 > share(watch, lambda h: 6 <= h < 10)
    assert share(watch, lambda h: h >= 18) > share(desk, lambda h: h >= 18)
    # A cell's drilldown reproduces its count.
    top = max(p["cells"], key=lambda c: c["count"])
    sel = top["selection"]
    recs = _records(
        cc, case_id, snapshot_id=body["result"]["snapshot_id"], file_id=["E1"],
        start=sel["start_utc"], end=sel["end_utc"], include_assumed=sel["include_assumed"],
        tz=NY, local_weekday=sel["local_cell"]["weekday"], local_hour=sel["local_cell"]["hour"],
    )  # fmt: skip
    assert len(recs) == top["count"] > 0


def test_event_windows_count_each_side_of_the_dst_change(cc: TestClient, case_id: str) -> None:
    event = datetime.fromisoformat(EXP["dst"]["us_spring_forward_utc"])
    week = timedelta(days=7)
    body = _get(
        cc, f"/v1/cases/{case_id}/timeline/event", event=event.isoformat(),
        duration_seconds=int(week.total_seconds()), file_id=["E1", "E6"], tz=NY,
    )  # fmt: skip
    p = body["result"]["payload"]
    times = _fixture_times("E1") + _fixture_times("E6")
    before = sum(1 for t in times if event - week <= t < event)
    after = sum(1 for t in times if event <= t < event + week)
    assert before > 0 and after > 0
    assert [w["count"] for w in p["windows"]] == [before, after]
    assert p["count_difference"] == after - before and p["event_label_is_annotation"] is True
    assert {s["file_id"] for s in p["sources"]} == {"E1", "E6"}
    assert _utc(p["event_utc"]) == event and p["event_local"].endswith("-04:00")


def test_turn_latency_measures_what_it_can_and_withholds_the_rest(
    cc: TestClient, case_id: str
) -> None:
    url = f"/v1/cases/{case_id}/timeline/latency"

    def convs(**params: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = _get(cc, url, **params)["result"]["payload"]["conversations"]
        return out

    # E1 has rows with no usable time in its one conversation: latency is withheld for it.
    (e1,) = convs(file_id=["E1"])
    assert (e1["status"], e1["withheld_reason"], e1["n_records"]) == (
        "withheld", "undated_row", EXP["d1"]["n_events"],
    )  # fmt: skip
    # E6 is fully dated: its speaker changes are the transitions the fixture implies.
    doc = json.loads((DEMO / EXP["exhibits"]["E6"]["filename"]).read_text(encoding="utf-8"))
    ordered = sorted(
        enumerate(doc["messages"]),
        key=lambda im: (datetime.fromisoformat(im[1]["timestamp"]).astimezone(UTC), im[0]),
    )
    who = [m["author"]["name"] for _, m in ordered]
    changes = sum(1 for a, b in itertools.pairwise(who) if a != b)
    (e6,) = convs(file_id=["E6"])
    assert e6["status"] == "measured" and e6["n_transitions"] == changes > 0
    assert e6["min_seconds"] <= e6["median_seconds"] <= e6["max_seconds"]
    # E2 has only assumed times: nothing is measured until the examiner opts in.
    (e2_off,) = convs(file_id=["E2"])
    assert e2_off["status"] == "withheld"
    (e2_on,) = convs(file_id=["E2"], include_assumed=True)
    assert e2_on["status"] == "measured" and e2_on["n_transitions"] > 0


def _reply_oracle(focus: str) -> dict[tuple[str, str], int]:
    """(direction, other account) -> reply count for E1, from the fixture file's reply ids."""
    doc = json.loads((DEMO / EXP["exhibits"]["E1"]["filename"]).read_text(encoding="utf-8"))
    msgs = [m for m in doc["messages"] if not m["author"]["isBot"]]
    owners = Counter(m["id"] for m in msgs)
    author = {m["id"]: m["author"]["name"] for m in msgs if owners[m["id"]] == 1}
    out: Counter[tuple[str, str]] = Counter()
    for m in msgs:
        ref = m.get("reference", {}).get("messageId")
        if ref not in author:  # missing or ambiguous parents form no edge
            continue
        a, b = m["author"]["name"], author[ref]
        if a == focus and b != focus:
            out["outgoing", b] += 1
        elif b == focus and a != focus:
            out["incoming", a] += 1
    return dict(out)


def test_communications_group_direct_and_unsupported_formats(cc: TestClient, case_id: str) -> None:
    events = _events(cc, case_id)
    snap = _get(cc, f"/v1/cases/{case_id}/evidence/events", limit=1)["snapshot"]["snapshot_id"]
    url = f"/v1/cases/{case_id}/communications"
    kinds = ["direct", "reply", "co_post"]

    # Group channel (E1): reply edges equal the fixture's, and everyone co-posts with the focus.
    desk = _account(events, "E1", "harbour-desk")
    body = _get(cc, url, focus=desk, edge_type=kinds)
    result, p = body["result"], body["result"]["payload"]
    assert result["observation_class"] == "observed_fact" and result["status"] == "partial"
    graph = {g["neighbor"]["label"]: g["edges"] for g in p["graph"]}
    assert set(graph) == {"tide-replies", "quay-watch", "pilot-line"}
    got = {
        (e["direction"], label): e["count"]
        for label, edges in graph.items()
        for e in edges
        if e["edge_type"] == "reply"
    }
    assert got == _reply_oracle("harbour-desk") and got
    assert all(any(e["edge_type"] == "co_post" for e in edges) for edges in graph.values())
    assert {s["edge_type"]: s["status"] for s in p["edge_types"]} == {
        "direct": "unavailable", "recipient": "unavailable",
        "reply": "available", "co_post": "available",
    }  # fmt: skip
    # The case holds one parent that is ambiguous and others that are missing.
    assert (p["replies"]["n_ambiguous"], p["replies"]["n_target_missing"]) == (1, 2)
    # Edge table and one edge's records (metadata only), in the same snapshot.
    edges = _paged(
        cc, f"{url}/edges", "edges", focus=desk, snapshot_id=result["snapshot_id"], edge_type=kinds
    )
    assert len(edges) == p["n_edges"] == 9
    reply_edge = next(
        e for e in edges if e["edge_type"] == "reply" and e["direction"] == "incoming"
    )
    records = _paged(
        cc, f"{url}/edges/{reply_edge['edge_id']}/records", "records",
        focus=desk, snapshot_id=result["snapshot_id"],
    )  # fmt: skip
    assert len(records) == reply_edge["n_records"] == 2 * reply_edge["count"]
    assert {r["role"] for r in records} == {"reply_child", "reply_parent"}
    co_post = next(e for e in edges if e["edge_type"] == "co_post")
    page = _get(
        cc, f"{url}/edges/{co_post['edge_id']}/records", focus=desk, snapshot_id=snap, limit=5
    )
    assert page["n_conversations"] == 1 and page["n_records"] == co_post["n_records"]

    # Direct chat (E2, Telegram): both directions plus replies; co-posting is unavailable.
    pilot = _account(events, "E2", "pilot-line")
    dm = _get(cc, url, focus=pilot, edge_type=kinds)["result"]
    (g,) = dm["payload"]["graph"]
    by_kind = {(e["edge_type"], e["direction"]): e["count"] for e in g["edges"]}
    assert g["neighbor"]["label"] == "harbour-desk"
    assert by_kind == {
        ("direct", "outgoing"): 20,
        ("direct", "incoming"): 20,
        ("reply", "incoming"): 20,
    }
    assert dm["payload"]["direct"]["n_focus_messages"] == 20
    support = {
        s["file_id"]: {x["edge_type"]: x["reason"] for x in s["support"]}
        for s in dm["payload"]["sources"]
    }
    assert support["E2"]["co_post"] == "not_a_group_conversation"

    # Email (E3): reply edges only; WhatsApp (E4) and mapped CSV (E5) have no reply ids and no
    # conversation kind, so nothing is inferred and the view says why.
    mail = _get(cc, url, focus=_account(events, "E3", "desk@harbour-demo.example"), edge_type=kinds)
    assert mail["result"]["payload"]["graph"][0]["neighbor"]["label"].endswith(
        "harbour-demo.example"
    )
    wa = _get(cc, url, focus=_account(events, "E4", "quay-watch"), edge_type=kinds)["result"]
    assert wa["status"] == "unavailable" and wa["payload"]["n_edges"] == 0
    assert support["E4"]["reply"] == "importer_has_no_reply_ids"
    assert support["E5"]["direct"] == "importer_has_no_conversation_kind"
    assert len(_paged(cc, f"{url}/accounts", "accounts", snapshot_id=snap)) == 16


def test_style_change_scan_runs_and_stays_exploratory(cc: TestClient, case_id: str) -> None:
    s = EXP["stream"]
    acct = _account(_events(cc, case_id, file_id=["E6"]), "E6", s["account_label"])
    body = _get(
        cc, f"/v1/cases/{case_id}/style-change", account_ref=acct,
        start=s["start"], reference_end=s["reference_end"], end=s["end"],
    )  # fmt: skip
    result = StyleChangeResult.model_validate(body["result"])
    p = result.payload
    assert result.observation_class == "algorithmic_candidate" and result.status == "ready"
    assert result.scope.file_ids == ("E6",)
    assert p.counts.n_account_messages == s["n_account_messages"]
    assert dict(p.counts.n_excluded) == s["excluded"]
    assert (p.counts.n_reference_windows, len(p.windows)) == (
        s["n_reference_windows"],
        s["n_windows"],
    )
    # The planted shift (after window 14) lies inside the localized region.
    loc = p.localization
    assert loc is not None and loc.status == "localized"
    assert loc.region_first <= s["shift_boundary"] <= loc.region_last
    # Exploratory: no claim, and an abstention until a null calibration passes the gate.
    assert p.claim_enabled is False and p.outcome == "abstain"
    assert p.abstentions == ("null_not_calibrated",)
    # The desk-account times cross the DST change; the scan is over UTC instants.
    assert _utc(s["start"]) < _utc(EXP["dst"]["us_spring_forward_utc"]) < _utc(s["end"])


def test_export_selects_results_without_text_and_is_recorded(cc: TestClient, case_id: str) -> None:
    events = _events(cc, case_id, file_id=["E1"])
    snap = _get(cc, f"/v1/cases/{case_id}/evidence/events", limit=1)["snapshot"]["snapshot_id"]
    items = [
        {"kind": "coverage", "scope": {"file_ids": ["E1", "E6"]}},
        {"kind": "timeline", "granularity": "day", "scope": {"file_ids": ["E1"]}},
        {"kind": "message", "ref": events[0]["ref"]},
    ]
    r = cc.post(f"/v1/cases/{case_id}/exports", json={"snapshot_id": snap, "items": items})
    assert r.status_code == 200, r.text
    out = r.json()
    doc = out["document"]
    assert doc["contains_message_text"] is False
    assert [i["status"] for i in doc["items"]] == ["available"] * 3
    assert {"E1", "E6"} <= {s["file_id"] for s in doc["sources"]}
    cov = {c["name"]: c["count"] for c in doc["items"][0]["result"]["coverage"]}
    assert cov["events"] == EXP["d1"]["n_events"] + EXP["stream"]["n_account_messages"] + 10
    history = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert [h["export_sha256"] for h in history if h["event"] == "case_exported"] == [
        out["document_sha256"]
    ]
    # Viewing one message is the only way text leaves: recorded, and never in logs or exports.
    view = cc.post(f"/v1/cases/{case_id}/evidence/message-view", json={"ref": events[0]["ref"]})
    assert view.status_code == 200 and view.json()["text"] in TEXTS
