"""Phase 05 relationships (handoff 1 + back-end of 3): observed communication edges.

Covers the rows of the roadmap's "Algorithm, fixtures and gates" table (verified direct
conversation, group co-posting, outside-range parent with ambiguous and missing replies, same
label and native id in two namespaces, a 1,000-account group), an independent brute-force
oracle over random small graphs across filters, timestamps and collisions, per-importer
capabilities and unsupported formats, pagination stability, drilldown cardinality and the
Harbour Dispatch reply edge. Every file and name here is synthetic.
"""

from __future__ import annotations

import json
import random
from collections import Counter
from collections.abc import Callable, Sequence, Set
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from ryuzaki_api.audit import AuditLog
from ryuzaki_api.evidence_events import conversation_kinds
from ryuzaki_api.settings import Settings
from ryuzaki_core.ingest import ParseResult, RawMessage
from ryuzaki_core.ingest.importers import import_discord, import_telegram
from ryuzaki_core.ingest.parsers import TimeBasis
from ryuzaki_core.ingest.projection import parse_revision, project_events
from ryuzaki_core.relationships import (
    IMPORTER_CAPABILITIES,
    EgoView,
    SourceEvents,
    ego_view,
    sort_edges,
)
from ryuzaki_core.schemas import AnalysisResult, EvidenceScope
from ryuzaki_core.schemas.relationships import (
    EDGE_TYPES,
    CommunicationsResult,
    ConversationKind,
    EdgeType,
)

from .conftest import FakeClock
from .test_evidence_foundation import HARBOUR, TEXTS, _case

CASE = "c" * 32
SNAP = "d" * 32
T0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
SYNTH = "synthetic line about the harbour tide tables"


# -- synthetic exhibits through the real projection -----------------------------------------


@dataclass(frozen=True)
class Msg:
    who: str
    conv: str | None = "conv"
    at: datetime | None = None
    basis: TimeBasis | None = "offset"
    mid: str | None = None
    reply_to: str | None = None


@dataclass(frozen=True)
class Exhibit:
    file_id: str
    importer: str
    messages: tuple[Msg, ...]
    kinds: tuple[tuple[str, ConversationKind | None], ...] = ()


def _parse(ex: Exhibit) -> ParseResult:
    kinds = dict(ex.kinds)
    return ParseResult(
        ex.file_id,
        "json_chat",
        tuple(
            RawMessage(
                index=i,
                speaker=m.who,
                text=f"{SYNTH} {i}",
                timestamp_utc=m.at if m.basis in ("offset", "zoneless") else None,
                conversation_id=m.conv,
                source_message_id=m.mid,
                reply_to=m.reply_to,
                time_basis=m.basis,
                conversation_kind=kinds.get(m.conv or ""),
            )
            for i, m in enumerate(ex.messages)
        ),
    )


def _source(ex: Exhibit) -> SourceEvents:
    parsed = _parse(ex)
    sha = (ex.file_id.lower() * 64)[:64].replace("e", "a")
    sha = "".join(c if c in "0123456789abcdef" else "0" for c in sha)
    events = project_events(
        parsed,
        case_id=CASE,
        file_id=ex.file_id,
        file_sha256=sha,
        importer=ex.importer,
        revision=parse_revision(ex.importer, None),
    )
    return SourceEvents(ex.file_id, ex.importer, events, dict(conversation_kinds(parsed)))


def _scope(
    start: datetime | None = None, end: datetime | None = None, files: Sequence[str] = ()
) -> EvidenceScope:
    dated = start is not None or end is not None
    return EvidenceScope(
        case_id=CASE,
        snapshot_id=SNAP,
        file_ids=tuple(files),
        start=start,
        end=end,
        undated="exclude" if dated else "include",
    )


def _ref(sources: Sequence[SourceEvents], file_id: str, label: str) -> str:
    src = next(s for s in sources if s.file_id == file_id)
    return next(e.account.account_ref for e in src.events if e.account_label == label)


def _view(
    exhibits: Sequence[Exhibit],
    focus: tuple[str, str],
    scope: EvidenceScope | None = None,
    types: Sequence[EdgeType] = EDGE_TYPES,
) -> tuple[EgoView, list[SourceEvents]]:
    sources = [_source(x) for x in exhibits]
    scope = scope or _scope()
    scoped = [s for s in sources if not scope.file_ids or s.file_id in scope.file_ids]
    view = ego_view(scoped, [], _ref(sources, *focus), scope, types)
    assert view is not None
    return view, sources


def _edges(view: EgoView) -> dict[tuple[str, str, str], Any]:
    return {(e.edge_type, e.direction, e.neighbor.label): e for e in view.edges}


def _at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


# -- the roadmap's fixture table ---------------------------------------------------------------


def test_verified_direct_conversation_with_reply() -> None:
    d = Exhibit(
        "E1",
        "discord",
        (
            Msg("A", "D", _at(0), mid="1"),
            Msg("B", "D", _at(2), mid="2", reply_to="1"),
        ),
        (("D", "direct"),),
    )
    view, _ = _view([d], ("E1", "A"))
    edges = _edges(view)
    assert set(edges) == {
        ("direct", "outgoing", "B"),
        ("direct", "incoming", "B"),
        ("reply", "incoming", "B"),
    }
    assert edges[("direct", "outgoing", "B")].count == 1
    assert edges[("direct", "incoming", "B")].count == 1
    reply = edges[("reply", "incoming", "B")]
    assert (reply.count, reply.count_unit, reply.n_records) == (1, "reply_event", 2)
    assert view.n_distinct_records == 2  # B's row supports both direct and reply evidence
    roles = [(r.role, r.event.ref.row_index) for r in view.records(reply.edge_id)]
    assert roles == [("reply_child", 1), ("reply_parent", 0)]
    assert len(view.neighbors) == 1 and len(view.neighbors[0].edges) == 3


def test_group_co_posting_is_not_direct() -> None:
    g = Exhibit(
        "E1",
        "telegram",
        (Msg("A", "G", _at(0)), Msg("C", "G", _at(5)), Msg("A", "G", _at(9))),
        (("G", "group"),),
    )
    view, _ = _view([g], ("E1", "A"))
    edges = _edges(view)
    assert set(edges) == {("co_post", "undirected", "C")}
    e = edges[("co_post", "undirected", "C")]
    assert (e.count, e.n_focus_posts, e.n_neighbor_posts, e.n_records) == (1, 2, 1, 3)
    (conv,) = view.conversations(e.edge_id)
    assert (conv.n_focus_posts, conv.n_neighbor_posts) == (2, 1)
    assert (conv.first_utc, conv.last_utc) == (_at(0), _at(9))
    assert view.direct.n_focus_messages == 0
    # Two observed speakers in an unmarked conversation are not a direct chat either.
    unmarked = Exhibit("E1", "telegram", g.messages, (("G", None),))
    view2, _ = _view([unmarked], ("E1", "A"))
    assert view2.edges == ()
    assert {s.edge_type: s.reason for s in view2.edge_types}["direct"] == (
        "conversation_kind_unknown"
    )


def test_outside_range_parent_and_unresolved_replies() -> None:
    g = Exhibit(
        "E1",
        "telegram",
        (
            Msg("A", "G", _at(0), mid="10"),  # outside the range: parent only
            Msg("X", "G", _at(1), mid="dup"),
            Msg("Y", "G", _at(2), mid="dup"),
            Msg("C", "G", _at(60), mid="11", reply_to="10"),
            Msg("C", "G", _at(61), mid="12", reply_to="dup"),
            Msg("C", "G", _at(62), mid="13", reply_to="missing"),
        ),
        (("G", "group"),),
    )
    view, _ = _view([g], ("E1", "A"), _scope(start=_at(30), end=_at(90)))
    edges = _edges(view)
    assert set(edges) == {("reply", "incoming", "C")}  # no co-post: A has no in-range post
    reply = edges[("reply", "incoming", "C")]
    assert (reply.count, reply.n_parents_outside_scope) == (1, 1)
    parent = view.records(reply.edge_id)[1]
    assert parent.role == "reply_parent" and parent.outside_scope
    r = view.replies
    assert (r.n_reply_events, r.n_resolved, r.n_ambiguous, r.n_target_missing) == (3, 1, 1, 1)
    assert view.focus_counts.n_records == 0


def test_same_label_and_native_id_in_two_namespaces_stay_apart() -> None:
    e1 = Exhibit(
        "E1",
        "discord",
        (Msg("A", "G1", _at(0), mid="41"), Msg("C", "G1", _at(1), mid="42", reply_to="41")),
        (("G1", "group"),),
    )
    e2 = Exhibit(
        "E2",
        "discord",
        (Msg("C", "G2", _at(2), mid="42"), Msg("A", "G2", _at(3), mid="43", reply_to="42")),
        (("G2", "group"),),
    )
    v1, sources = _view([e1, e2], ("E1", "A"))
    assert _ref(sources, "E1", "C") != _ref(sources, "E2", "C")
    assert {e.neighbor.file_id for e in v1.edges} == {"E1"}
    assert {k for k in _edges(v1)} == {("reply", "incoming", "C"), ("co_post", "undirected", "C")}
    # E2's reply to "42" resolves inside E2 only (to E2's C), never to E1's message 42.
    v2, _ = _view([e1, e2], ("E2", "A"))
    out = _edges(v2)[("reply", "outgoing", "C")]
    assert out.neighbor.account.account_ref == _ref(sources, "E2", "C")
    assert v2.replies.n_resolved == 2  # scope-level: both exhibits' replies


def test_thousand_account_group_is_capped_without_pair_expansion() -> None:
    msgs = [Msg("A", "G", _at(0))] + [Msg(f"u{i:04d}", "G", _at(1 + i % 50)) for i in range(999)]
    g = Exhibit("E1", "telegram", tuple(msgs), (("G", "group"),))
    view, _ = _view([g], ("E1", "A"), types=("co_post",))
    assert len(view.edges) == len(view.neighbors) == 999
    assert all(e.edge_type == "co_post" and e.count == 1 for e in view.edges)
    # Only focus-incident candidates exist: no edge between two other accounts.
    assert len(view._accs) == 999
    assert view.n_distinct_records == 1000
    # A non-member focus enumerates nothing.
    alone = Exhibit(
        "E1", "telegram", (*msgs, Msg("Z", "H", _at(5))), (("G", "group"), ("H", "group"))
    )
    lone, _ = _view([alone], ("E1", "Z"), types=("co_post",))
    assert lone.edges == () and lone._accs == {}


# -- direct conversation corner cases --------------------------------------------------------


def test_direct_with_unobserved_or_conflicting_participants() -> None:
    one = Exhibit(
        "E1", "discord", (Msg("A", "D", _at(0)), Msg("A", "D", _at(1))), (("D", "direct"),)
    )
    view, _ = _view([one], ("E1", "A"))
    assert view.edges == ()
    assert (view.direct.n_focus_messages, view.direct.n_recipient_unobserved) == (2, 2)
    three = Exhibit(
        "E1",
        "discord",
        (Msg("A", "D", _at(0)), Msg("B", "D", _at(1)), Msg("C", "D", _at(2))),
        (("D", "direct"),),
    )
    view3, _ = _view([three], ("E1", "A"))
    assert view3.edges == () and view3.direct.n_conflicting_conversations == 1


def test_self_replies_and_undated_records_are_labelled() -> None:
    d = Exhibit(
        "E1",
        "discord",
        (
            Msg("A", "D", _at(0), mid="1"),
            Msg("A", "D", _at(1), mid="2", reply_to="1"),
            Msg("B", "D", None, basis="unreadable", mid="3", reply_to="2"),
            Msg("B", "D", _at(3), basis="zoneless", mid="4"),
        ),
        (("D", "direct"),),
    )
    view, _ = _view([d], ("E1", "A"))
    assert view.replies.n_self_replies == 1
    e = _edges(view)
    incoming = e[("direct", "incoming", "B")]
    assert (incoming.count, incoming.n_time_unknown, incoming.n_time_assumed) == (2, 1, 1)
    # A dated query drops the undated record from every count.
    dated, _ = _view([d], ("E1", "A"), _scope(start=_at(-60), end=_at(60)))
    assert _edges(dated)[("direct", "incoming", "B")].count == 1
    assert ("reply", "incoming", "B") not in _edges(dated)


def test_unsupported_importers_disable_edge_types() -> None:
    msgs = (Msg("A", "G", _at(0), mid="1"), Msg("B", "G", _at(1), mid="2", reply_to="1"))
    for importer in ("mapped", "txt", "whatsapp", "json"):
        view, _ = _view([Exhibit("E1", importer, msgs, (("G", "group"),))], ("E1", "A"))
        assert view.edges == ()
        reasons = {s.edge_type: (s.status, s.reason) for s in view.edge_types}
        assert reasons == {
            "direct": ("unavailable", "importer_has_no_conversation_kind"),
            "recipient": ("unavailable", "importer_has_no_recipient_field"),
            "reply": ("unavailable", "importer_has_no_reply_ids"),
            "co_post": ("unavailable", "importer_has_no_conversation_kind"),
        }
        assert view.replies.n_reply_events == 0
    email, _ = _view([Exhibit("E1", "email", msgs, (("G", "group"),))], ("E1", "A"))
    assert {(e.edge_type, e.direction) for e in email.edges} == {("reply", "incoming")}
    assert {n for n, c in IMPORTER_CAPABILITIES.items() if c.explicit_recipient} == {"email"}


def test_sort_orders_are_total_on_ties() -> None:
    g = Exhibit(
        "E1",
        "telegram",
        tuple(
            [Msg("A", "G", _at(0))]
            + [Msg(w, "G", _at(5)) for w in ("delta", "alpha", "charlie", "bravo")]
        ),
        (("G", "group"),),
    )
    view, _ = _view([g], ("E1", "A"))
    for sort in ("evidence", "count", "recent"):
        order = [e.neighbor.label for e in sort_edges(view.edges, sort)]
        assert order == ["alpha", "bravo", "charlie", "delta"]
        assert order == [e.neighbor.label for e in sort_edges(reversed(view.edges), sort)]
    assert [n.neighbor.label for n in view.neighbors] == ["alpha", "bravo", "charlie", "delta"]


# -- brute-force oracle ------------------------------------------------------------------------

_REPLY = {"discord", "telegram", "email"}
_KINDS = {"discord", "telegram"}


def _oracle(
    exhibits: Sequence[Exhibit], focus: tuple[str, str], scope: EvidenceScope
) -> tuple[dict[tuple[str, str, str], dict[str, Any]], tuple[int, int, int, int, int]]:
    """Edges straight from the message lists, by exhaustive pair and lookup scans."""

    def admitted(m: Msg) -> bool:
        if m.basis not in ("offset", "zoneless"):
            return scope.undated != "exclude"
        assert m.at is not None
        return (scope.start is None or m.at >= scope.start) and (
            scope.end is None or m.at < scope.end
        )

    scoped = [x for x in exhibits if not scope.file_ids or x.file_id in scope.file_ids]
    home = next(x for x in scoped if x.file_id == focus[0])
    me = focus[1]
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    def add(key: tuple[str, str, str], counted: set[int], parents: Set[int] = frozenset()) -> None:
        e = edges.setdefault(key, {"counted": set(), "parents": set(), "convs": {}})
        e["counted"] |= counted
        e["parents"] |= parents

    n = [0, 0, 0, 0, 0]  # replies, resolved, ambiguous, missing, self
    for x in scoped:
        if x.importer not in _REPLY:
            continue
        for i, m in enumerate(x.messages):
            if m.reply_to is None or not admitted(m):
                continue
            n[0] += 1
            hits = [j for j, p in enumerate(x.messages) if p.mid == m.reply_to]
            if len(hits) != 1:
                n[2 if hits else 3] += 1
                continue
            n[1] += 1
            parent = x.messages[hits[0]]
            if parent.who == m.who:
                n[4] += 1
            elif x is home and m.who == me:
                add(("reply", "outgoing", parent.who), {i}, {hits[0]})
            elif x is home and parent.who == me:
                add(("reply", "incoming", m.who), {i}, {hits[0]})
    kinds = dict(home.kinds) if home.importer in _KINDS else {}
    for conv, kind in kinds.items():
        rows = [(i, m) for i, m in enumerate(home.messages) if m.conv == conv]
        people = {m.who for _, m in rows}
        if kind == "direct" and len(people) == 2 and me in people:
            (other,) = people - {me}
            for i, m in rows:
                if admitted(m):
                    add(("direct", "outgoing" if m.who == me else "incoming", other), {i})
        if kind == "group":
            for other in sorted(people - {me}):
                mine = {i for i, m in rows if m.who == me and admitted(m)}
                theirs = {i for i, m in rows if m.who == other and admitted(m)}
                if mine and theirs:
                    add(("co_post", "undirected", other), set())
                    edges[("co_post", "undirected", other)]["convs"][conv] = (mine, theirs)
    return edges, (n[0], n[1], n[2], n[3], n[4])


def _random_exhibits(rng: random.Random) -> list[Exhibit]:
    out = []
    for k in range(rng.randint(1, 3)):
        importer = rng.choice(["discord", "telegram", "email", "mapped"])
        convs = [f"c{j}" for j in range(rng.randint(1, 3))]
        choices: list[ConversationKind | None] = ["direct", "group", None]
        kinds = tuple((c, rng.choice(choices)) for c in convs)
        people = rng.sample(["A", "B", "C", "D", "E"], rng.randint(1, 5))
        if "A" not in people:
            people.append("A")
        msgs: list[Msg] = []
        for i in range(rng.randint(1, 14)):
            roll = rng.random()
            basis: TimeBasis | None = (
                "offset"
                if roll < 0.7
                else "zoneless"
                if roll < 0.85
                else rng.choice([None, "unreadable"])
            )
            at = _at(rng.randrange(0, 240, 15)) if basis in ("offset", "zoneless") else None
            mid = rng.choice([str(i), str(i), str(rng.randrange(4))])  # some duplicates
            reply_to = rng.choice([None, None, str(rng.randrange(i + 3))])
            who = rng.choice(people)
            if i == 0:
                who = "A"
            msgs.append(Msg(who, rng.choice(convs), at, basis, mid, reply_to))
        out.append(Exhibit(f"E{k + 1}", importer, tuple(msgs), kinds))
    return out


@pytest.mark.parametrize("seed", range(250))
def test_ego_view_matches_brute_force_oracle(seed: int) -> None:
    rng = random.Random(seed)
    exhibits = _random_exhibits(rng)
    home = rng.choice(exhibits)
    start = _at(rng.randrange(-30, 120, 15)) if rng.random() < 0.5 else None
    end = (
        start + timedelta(minutes=rng.randrange(15, 200, 15))
        if start and rng.random() < 0.7
        else None
    )
    files = sorted(
        {home.file_id, *rng.sample([x.file_id for x in exhibits], rng.randint(0, len(exhibits)))}
    )
    scope = _scope(start, end, files if rng.random() < 0.5 else ())
    view, sources = _view(exhibits, (home.file_id, "A"), scope)
    expected, replies = _oracle(exhibits, (home.file_id, "A"), scope)
    r = view.replies
    assert (
        r.n_reply_events,
        r.n_resolved,
        r.n_ambiguous,
        r.n_target_missing,
        r.n_self_replies,
    ) == replies
    got = _edges(view)
    assert set(got) == set(expected), seed
    all_keys: set[int] = set()
    for key, want in expected.items():
        e = got[key]
        if key[0] == "co_post":
            mine = set().union(*(m for m, _ in want["convs"].values()))
            theirs = set().union(*(t for _, t in want["convs"].values()))
            rows = mine | theirs
            assert e.count == len(want["convs"])
            assert (e.n_focus_posts, e.n_neighbor_posts) == (
                sum(len(m) for m, _ in want["convs"].values()),
                sum(len(t) for _, t in want["convs"].values()),
            )
            counted = rows
        else:
            rows = want["counted"] | want["parents"]
            counted = want["counted"]
            assert e.count == len(counted)
        assert e.n_records == len(rows)
        got_rows = [rec.event.ref.row_index for rec in view.records(e.edge_id)]
        assert sorted(got_rows) == sorted(rows) and len(got_rows) == len(set(got_rows))
        msgs = home.messages
        times = [msgs[i].at for i in counted if msgs[i].at is not None]
        assert (e.first_utc, e.last_utc) == ((min(times), max(times)) if times else (None, None))
        assert e.n_time_assumed == sum(msgs[i].basis == "zoneless" for i in counted)
        assert e.n_time_unknown == sum(msgs[i].at is None for i in counted)
        all_keys |= rows
    assert view.n_distinct_records == len(all_keys)
    # Edge ids are unique, stable and the same as a recomputation.
    again, _ = _view(exhibits, (home.file_id, "A"), scope)
    assert [e.edge_id for e in again.edges] == [e.edge_id for e in view.edges]
    assert len({e.edge_id for e in view.edges}) == len(view.edges)
    del sources


# -- importers ---------------------------------------------------------------------------------


def test_importers_read_explicit_conversation_kinds() -> None:
    def discord(kind: str | None) -> str:
        chan: dict[str, Any] = {"id": "c1"} | ({"type": kind} if kind else {})
        msg = {"id": "1", "timestamp": "2026-03-01T10:00:00+00:00", "content": SYNTH}
        return json.dumps({"channel": chan, "messages": [msg | {"author": {"name": "a"}}]})

    for kind, expected in (
        ("DirectTextChat", "direct"),
        ("GuildTextChat", "group"),
        ("GuildNewsChat", None),
        (None, None),
    ):
        (m,) = import_discord(discord(kind), source_id="x").messages
        assert m.conversation_kind == expected

    def telegram(kind: str) -> str:
        msg = {
            "id": 1,
            "type": "message",
            "date": "2026-03-01T10:00:00",
            "from": "a",
            "text": SYNTH,
        }
        return json.dumps({"id": 9, "type": kind, "messages": [msg]})

    for kind, expected in (
        ("personal_chat", "direct"),
        ("private_supergroup", "group"),
        ("public_channel", None),
    ):
        (m,) = import_telegram(telegram(kind), source_id="x").messages
        assert m.conversation_kind == expected


# -- API ---------------------------------------------------------------------------------------


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, clock: FakeClock) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=AuditLog(clock))


def _discord_json(kind: str | None, msgs: list[tuple[str, str, int, str | None]]) -> bytes:
    """(author, id, minute, reply-to id) rows of a DiscordChatExporter file."""
    chan: dict[str, Any] = {"id": "chan-1", "name": "synthetic"} | ({"type": kind} if kind else {})
    out = []
    for who, mid, minute, reply in msgs:
        m: dict[str, Any] = {
            "id": mid,
            "type": "Reply" if reply else "Default",
            "timestamp": (T0 + timedelta(minutes=minute)).isoformat(),
            "content": f"{SYNTH} {mid}",
            "author": {"id": f"user-{who}", "name": who, "isBot": False},
        }
        if reply:
            m["reference"] = {"messageId": reply}
        out.append(m)
    guild = {"id": "guild-1", "name": "synthetic"}
    return json.dumps({"guild": guild, "channel": chan, "messages": out}).encode()


def _telegram_json(kind: str, posters: list[str]) -> bytes:
    msgs = [
        {
            "id": i + 1,
            "type": "message",
            "date": (T0 + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%S"),
            "from": who,
            "from_id": f"user-{who}",
            "text": f"{SYNTH} {i}",
        }
        for i, who in enumerate(posters)
    ]
    return json.dumps({"name": "synthetic", "type": kind, "id": 5, "messages": msgs}).encode()


def _new_case(c: TestClient, files: list[tuple[str, bytes]]) -> str:
    r = c.post("/v1/cases", json={"name": "Communications synthetic"})
    assert r.status_code == 201, r.text
    case_id: str = r.json()["case_id"]
    for fid, data in files:
        r = c.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (f"{fid}.json", data, "application/json")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return case_id


def _accounts(c: TestClient, case_id: str, snapshot_id: str, **params: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    cursor = None
    while True:
        q = {"snapshot_id": snapshot_id, "limit": 2, **params} | (
            {"cursor": cursor} if cursor else {}
        )
        r = c.get(f"/v1/cases/{case_id}/communications/accounts", params=q)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        out += r.json()["accounts"]
        cursor = r.json()["next_cursor"]
        if cursor is None:
            assert r.json()["n_accounts"] == len(out)
            return out


def _snapshot(c: TestClient, case_id: str) -> str:
    snap: str = c.get(f"/v1/cases/{case_id}/evidence/events", params={"limit": 1}).json()[
        "snapshot"
    ]["snapshot_id"]
    return snap


def _focus(c: TestClient, case_id: str, file_id: str, label: str) -> str:
    rows = _accounts(c, case_id, _snapshot(c, case_id))
    ref: str = next(
        a["account"]["account"]["account_ref"]
        for a in rows
        if a["account"]["file_id"] == file_id and a["account"]["label"] == label
    )
    return ref


def _comms(c: TestClient, case_id: str, **params: Any) -> dict[str, Any]:
    r = c.get(f"/v1/cases/{case_id}/communications", params=params)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body: dict[str, Any] = r.json()
    return body


def _paged(
    c: TestClient, url: str, key: str, limit: int, **params: Any
) -> tuple[list[Any], dict[str, Any]]:
    out: list[Any] = []
    cursor = None
    while True:
        q = {**params, "limit": limit} | ({"cursor": cursor} if cursor else {})
        r = c.get(url, params=q)
        assert r.status_code == 200, r.text
        assert r.headers["cache-control"] == "no-store"
        page = r.json()
        out += page[key]
        cursor = page["next_cursor"]
        if cursor is None:
            return out, page


def _check_drilldowns(c: TestClient, case_id: str, body: dict[str, Any], **params: Any) -> None:
    """Every edge's paged records equal its n_records, in the same snapshot."""
    result = body["result"]
    base = {
        "snapshot_id": result["snapshot_id"],
        "focus": result["payload"]["focus"]["account"]["account_ref"],
        **params,
    }
    edges, page = _paged(
        c,
        f"/v1/cases/{case_id}/communications/edges",
        "edges",
        3,
        **base,
        edge_type=result["payload"]["edge_types_requested"],
    )
    assert page["n_edges"] == len(edges) == result["payload"]["n_edges"]
    for e in edges:
        records, rp = _paged(
            c,
            f"/v1/cases/{case_id}/communications/edges/{e['edge_id']}/records",
            "records",
            2,
            **base,
        )
        assert rp["edge"] == e
        assert len(records) == rp["n_records"] == e["n_records"]
        refs = [(r["event"]["ref"]["file_id"], r["event"]["ref"]["row_index"]) for r in records]
        assert len(set(refs)) == len(refs)
        if e["edge_type"] == "co_post":
            assert rp["n_conversations"] == e["count"]


def test_api_direct_reply_and_drilldown(cc: TestClient) -> None:
    dm = _discord_json(
        "DirectTextChat", [("ana", "1", 0, None), ("ben", "2", 2, "1"), ("ana", "3", 4, "404")]
    )
    case_id = _new_case(cc, [("E1", dm)])
    focus = _focus(cc, case_id, "E1", "ana")
    body = _comms(cc, case_id, focus=focus)
    result = body["result"]
    AnalysisResult.model_validate(result)
    CommunicationsResult.model_validate(result)
    p = result["payload"]
    assert (
        result["feature"] == "communication_edges"
        and result["observation_class"] == "observed_fact"
    )
    assert result["status"] == "ready" and p["time_scope"] == "all_observations"
    assert p["edge_types_requested"] == ["direct", "reply"]
    kinds = {(e["edge_type"], e["direction"]): e["count"] for g in p["graph"] for e in g["edges"]}
    assert kinds == {("direct", "outgoing"): 2, ("direct", "incoming"): 1, ("reply", "incoming"): 1}
    assert p["replies"]["n_target_missing"] == 1 and p["replies"]["n_focus_unresolved"] == 1
    assert {s["edge_type"]: s["status"] for s in p["edge_types"]} == {
        "direct": "available",
        "recipient": "unavailable",
        "reply": "available",
        "co_post": "unavailable",
    }
    assert p["sources"][0]["capability"]["conversation_kind_field"] == "channel.type"
    _check_drilldowns(cc, case_id, body)
    # Co-posting is separately selectable; in a direct conversation it is unavailable.
    only = _comms(cc, case_id, focus=focus, edge_type=["co_post"])["result"]
    assert only["status"] == "unavailable" and only["reasons"] == ["edge_type_unavailable"]
    assert only["payload"]["n_edges"] == 0
    assert {s["edge_type"]: s["reason"] for s in only["payload"]["edge_types"]}["co_post"] == (
        "not_a_group_conversation"
    )


def test_api_group_cap_and_table_paging(cc: TestClient) -> None:
    posters = ["focus"] + [f"acct{i:04d}" for i in range(999)] + ["focus"]
    case_id = _new_case(cc, [("E1", _telegram_json("private_supergroup", posters))])
    focus = _focus(cc, case_id, "E1", "focus")
    body = _comms(cc, case_id, focus=focus, edge_type=["co_post"])
    p = body["result"]["payload"]
    assert (p["n_neighbors"], len(p["graph"]), p["n_neighbors_omitted"]) == (999, 50, 949)
    assert p["graph_limit"] == 50
    assert all(g["edges"][0]["n_focus_posts"] == 2 for g in p["graph"])
    snap = body["result"]["snapshot_id"]
    url = f"/v1/cases/{case_id}/communications/edges"
    base = {"snapshot_id": snap, "focus": focus, "edge_type": ["co_post"]}
    edges, page = _paged(cc, url, "edges", 200, **base)
    assert page["n_edges"] == len(edges) == 999
    assert len({e["edge_id"] for e in edges}) == 999
    # Pages are stable: a second walk with another page size gives the same order.
    again, _ = _paged(cc, url, "edges", 77, **base)
    assert [e["edge_id"] for e in again] == [e["edge_id"] for e in edges]
    # The graph is the top of the ranking, and every graph edge is in the table.
    table = {e["edge_id"] for e in edges}
    assert all(g["edges"][0]["edge_id"] in table for g in p["graph"])
    # Search and sort.
    hits, _ = _paged(cc, url, "edges", 50, **base, q="ACCT000")
    assert len(hits) == 10
    recent, _ = _paged(cc, url, "edges", 200, **base, sort="recent")
    # Every edge ends at the focus account's last post: a tie, broken by label.
    assert [e["neighbor"]["label"] for e in recent[:2]] == ["acct0000", "acct0001"]
    # A cursor belongs to its query and snapshot.
    first = cc.get(url, params={**base, "limit": 10}).json()
    r = cc.get(url, params={**base, "limit": 10, "sort": "count", "cursor": first["next_cursor"]})
    assert r.status_code == 400 and r.json()["code"] == "cursor_mismatch"
    one = edges[0]["edge_id"]
    records, rp = _paged(cc, f"{url}/{one}/records", "records", 1, snapshot_id=snap, focus=focus)
    assert [x["role"] for x in records] == ["focus_post", "neighbor_post", "focus_post"]
    assert rp["n_conversations"] == 1 and rp["conversations"][0]["n_focus_posts"] == 2


def test_api_namespaces_unsupported_and_errors(cc: TestClient) -> None:
    e1 = _discord_json("GuildTextChat", [("C", "42", 0, None), ("A", "43", 1, "42")])
    e2 = _discord_json("GuildTextChat", [("C", "42", 0, None), ("B", "44", 1, "42")])
    chat = (
        b"[2026-03-01 10:00:00] A: "
        + SYNTH.encode()
        + b"\n[2026-03-01 10:01:00] C: "
        + SYNTH.encode()
        + b"\n"
    )
    case_id = _new_case(cc, [("E1", e1), ("E2", e2)])
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("E3.txt", chat, "text/plain")},
        data={"file_id": "E3"},
    )
    assert r.status_code == 201, r.text
    snap = _snapshot(cc, case_id)
    accounts = _accounts(cc, case_id, snap)
    labels = Counter(a["account"]["label"] for a in accounts)
    assert labels["C"] == 3  # one per exhibit, never merged
    focus = _focus(cc, case_id, "E1", "A")
    p = _comms(cc, case_id, focus=focus, edge_type=["reply", "co_post"])["result"]["payload"]
    assert {(g["neighbor"]["file_id"], g["neighbor"]["label"]) for g in p["graph"]} == {("E1", "C")}
    caps = {s["file_id"]: s for s in p["sources"]}
    assert caps["E3"]["support"][2] == {
        "edge_type": "reply",
        "status": "unavailable",
        "reason": "importer_has_no_reply_ids",
    }
    assert p["replies"]["n_resolved"] == 2  # E1 and E2, each inside its own exhibit
    txt_focus = _focus(cc, case_id, "E3", "A")
    t = _comms(cc, case_id, focus=txt_focus)["result"]
    assert t["status"] == "unavailable" and t["payload"]["n_edges"] == 0
    # Errors use the envelope.
    base = f"/v1/cases/{case_id}/communications"
    r = cc.get(base, params={"focus": "f" * 32})
    assert r.status_code == 422 and r.json()["code"] == "unknown_account_ref"
    r = cc.get(f"{base}/edges/{'e' * 32}/records", params={"focus": focus, "snapshot_id": snap})
    assert r.status_code == 404 and r.json()["code"] == "edge_not_found"
    r = cc.get(f"{base}/edges", params={"focus": focus, "snapshot_id": "0" * 32})
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    r = cc.get(base, params={"focus": focus, "edge_type": "influence"})
    assert r.status_code in (400, 422)
    r = cc.get(base, params={"focus": focus, "start": "2026-03-01T10:00:00"})
    assert r.status_code == 400 and r.json()["code"] == "invalid_scope"


def test_api_dated_range_excludes_undated(cc: TestClient) -> None:
    dm = _discord_json("DirectTextChat", [("ana", "1", 0, None), ("ben", "2", 30, "1")])
    case_id = _new_case(cc, [("E1", dm)])
    focus = _focus(cc, case_id, "E1", "ana")
    rng = {
        "start": (T0 + timedelta(minutes=10)).isoformat(),
        "end": (T0 + timedelta(hours=1)).isoformat(),
    }
    body = _comms(cc, case_id, focus=focus, **rng)
    p = body["result"]["payload"]
    assert p["time_scope"] == "dated_range" and body["result"]["scope"]["undated"] == "exclude"
    edges = {(e["edge_type"], e["direction"]): e for g in p["graph"] for e in g["edges"]}
    assert set(edges) == {("direct", "incoming"), ("reply", "incoming")}
    assert edges[("reply", "incoming")]["n_parents_outside_scope"] == 1
    _check_drilldowns(cc, case_id, body, **rng)


def test_harbour_dispatch_reply_edge_and_no_text(
    cc: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    case_id = _case(cc, HARBOUR)
    focus = _focus(cc, case_id, "E1", "harbour-desk")
    body = _comms(cc, case_id, focus=focus)
    result, p = body["result"], body["result"]["payload"]
    assert result["status"] == "partial" and result["reasons"] == ["edge_type_unavailable"]
    support = {
        s["file_id"]: {x["edge_type"]: x["reason"] for x in s["support"]} for s in p["sources"]
    }
    assert support["E1"] == {
        "direct": "conversation_kind_unknown",
        "recipient": "importer_has_no_recipient_field",
        "reply": None,
        "co_post": "conversation_kind_unknown",
    }
    assert support["E2"]["reply"] == "importer_has_no_reply_ids"
    (g,) = p["graph"]
    (edge,) = g["edges"]
    assert (g["neighbor"]["label"], g["neighbor"]["file_id"]) == ("tide-replies", "E1")
    assert (edge["edge_type"], edge["direction"], edge["count"], edge["n_records"]) == (
        "reply",
        "incoming",
        1,
        2,
    )
    assert p["replies"] == {
        "n_reply_events": 2,
        "n_resolved": 1,
        "n_ambiguous": 0,
        "n_target_missing": 1,
        "n_self_replies": 0,
        "n_focus_unresolved": 0,
    }
    records, _ = _paged(
        cc,
        f"/v1/cases/{case_id}/communications/edges/{edge['edge_id']}/records",
        "records",
        50,
        snapshot_id=result["snapshot_id"],
        focus=focus,
    )
    child, parent = records
    assert child["role"] == "reply_child" and child["event"]["native_message_id"] == "1002"
    assert child["event"]["reply"]["status"] == "resolved"
    assert child["event"]["reply"]["target"] == parent["event"]["ref"]
    assert parent["role"] == "reply_parent" and parent["event"]["native_message_id"] == "1001"
    assert parent["event"]["ref"]["file_sha256"] == HARBOUR["exhibits"]["E1"]["sha256"]
    # Same label in E2 is another account and has no edge to E1's accounts.
    e2 = _focus(cc, case_id, "E2", "harbour-desk")
    assert e2 != focus
    assert _comms(cc, case_id, focus=e2)["result"]["payload"]["n_edges"] == 0
    blob = json.dumps(body) + json.dumps(records)
    assert not any(t in blob for t in TEXTS)
    assert not any(t in rec.getMessage() for rec in caplog.records for t in TEXTS)


def test_cached_view_never_outlives_its_source(cc: TestClient, tmp_path: Path) -> None:
    """A warm view re-checks the exhibit bytes: a changed focus exhibit is unavailable, a
    deleted case is gone, and a new exhibit stops paging an older snapshot."""
    dm = _discord_json("DirectTextChat", [("ana", "1", 0, None), ("ben", "2", 2, "1")])
    case_id = _new_case(cc, [("E1", dm)])
    focus = _focus(cc, case_id, "E1", "ana")
    warm = _comms(cc, case_id, focus=focus)
    assert _comms(cc, case_id, focus=focus)["result"]["result_id"] == warm["result"]["result_id"]
    snap = warm["result"]["snapshot_id"]
    more = _discord_json("GuildTextChat", [("cy", "9", 0, None)])
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("E2.json", more, "application/json")},
        data={"file_id": "E2"},
    )
    assert r.status_code == 201, r.text
    r = cc.get(
        f"/v1/cases/{case_id}/communications/edges", params={"focus": focus, "snapshot_id": snap}
    )
    assert r.status_code == 409 and r.json()["code"] == "snapshot_changed"
    path = tmp_path / "store" / case_id / "files" / "E1.bin"
    path.write_bytes(path.read_bytes() + b"\n")
    r = cc.get(f"/v1/cases/{case_id}/communications", params={"focus": focus})
    assert r.status_code == 409 and r.json()["code"] == "source_unavailable"
    assert cc.delete(f"/v1/cases/{case_id}").status_code in (200, 204)
    r = cc.get(f"/v1/cases/{case_id}/communications", params={"focus": focus})
    assert r.status_code == 404


# -- the case time policy (full-site review: Communications follows it, like the Timeline) ----


def test_dated_range_follows_the_time_policy() -> None:
    """In a dated range a zoneless (assumed) time counts only when the policy includes assumed
    times; with no range every observation counts whatever the policy."""
    d = Exhibit(
        "E1",
        "discord",
        (
            Msg("A", "D", _at(0), mid="1"),
            Msg("B", "D", _at(1), mid="2", reply_to="1"),
            Msg("B", "D", _at(2), basis="zoneless", mid="3", reply_to="1"),
        ),
        (("D", "direct"),),
    )
    sources = [_source(d)]
    focus = _ref(sources, "E1", "A")
    dated = _scope(start=_at(-60), end=_at(60))

    def incoming(scope: EvidenceScope, include_assumed: bool) -> tuple[int, int]:
        view = ego_view(sources, [], focus, scope, EDGE_TYPES, include_assumed)
        assert view is not None
        e = _edges(view)[("direct", "incoming", "B")]
        return e.count, e.n_time_assumed

    assert incoming(dated, True) == (2, 1)
    assert incoming(dated, False) == (1, 0)
    assert incoming(_scope(), False) == incoming(_scope(), True) == (2, 1)


def test_api_time_policy_in_every_communications_route(cc: TestClient) -> None:
    case_id = _case(cc, HARBOUR)
    snap = _snapshot(cc, case_id)
    rng = {"start": "2000-01-01T00:00:00Z", "end": "2100-01-01T00:00:00Z"}
    changed = 0
    for row in _accounts(cc, case_id, snap):
        focus = row["account"]["account"]["account_ref"]
        both = _comms(cc, case_id, focus=focus, include_assumed=True, **rng)
        explicit = _comms(cc, case_id, focus=focus, **rng)
        assert both["time_policy"] == {"include_assumed": True, "label": "explicit_and_assumed"}
        assert explicit["time_policy"] == {"include_assumed": False, "label": "explicit_only"}
        fb = both["result"]["payload"]["focus_counts"]
        fe = explicit["result"]["payload"]["focus_counts"]
        assert fe["n_time_assumed"] == 0
        assert fe["n_records"] == fb["n_records"] - fb["n_time_assumed"]
        assert both["result"]["result_id"] != explicit["result"]["result_id"]
        for g in explicit["result"]["payload"]["graph"]:
            assert all(x["n_time_assumed"] == 0 for x in g["edges"])
        changed += fb["n_time_assumed"] > 0
        # Without a range the policy changes nothing that is counted.
        nb = _comms(cc, case_id, focus=focus, include_assumed=True)["result"]["payload"]
        ne = _comms(cc, case_id, focus=focus)["result"]["payload"]
        assert nb["focus_counts"] == ne["focus_counts"]
        # The edge table reads the same policy.
        page = cc.get(
            f"/v1/cases/{case_id}/communications/edges",
            params={"focus": focus, "snapshot_id": snap, **rng},
        ).json()
        assert all(e["n_time_assumed"] == 0 for e in page["edges"])
    assert changed, "the fixture must hold an account with assumed times"
    # So does the account picker's per-account count.
    totals = {
        p: sum(a["n_records"] for a in _accounts(cc, case_id, snap, include_assumed=p, **rng))
        for p in (True, False)
    }
    assert totals[False] < totals[True]
