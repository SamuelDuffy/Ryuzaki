"""Native account keys (fix-native-account-keys): Telegram and Discord accounts are keyed by the
platform's own account id, so two people sharing a display name are two accounts. Every name,
id and text here is synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from textstyle_core.ingest import PARSER_VERSION, ParseResult, group_by_speaker
from textstyle_core.ingest.importers import import_discord, import_telegram, import_whatsapp
from textstyle_core.ingest.parsers import identity_basis
from textstyle_core.ingest.projection import (
    PROJECTION_REVISION,
    account_ref,
    event_identity_basis,
    parse_revision,
    project_events,
)
from textstyle_core.schemas.evidence import digest_id
from textstyle_core.windows import TOKENIZER_NAME

CASE = "c" * 32
REV = "d" * 32
SHA = "0" * 64
SYNTH = "synthetic line about tide tables"


def _telegram(rows: list[tuple[str, str | None]]) -> str:
    """(display name, from_id or None) per message."""
    msgs: list[dict[str, Any]] = []
    for i, (name, fid) in enumerate(rows):
        m: dict[str, Any] = {
            "id": i + 1,
            "type": "message",
            "date": f"2026-01-01T10:00:{i:02d}",
            "from": name,
            "text": f"{SYNTH} {i}",
        }
        if fid is not None:
            m["from_id"] = fid
        msgs.append(m)
    return json.dumps({"name": "synthetic", "type": "private_group", "id": 7, "messages": msgs})


def _discord(rows: list[tuple[str, str | None]]) -> str:
    msgs: list[dict[str, Any]] = []
    for i, (name, aid) in enumerate(rows):
        author: dict[str, Any] = {"name": name, "isBot": False}
        if aid is not None:
            author["id"] = aid
        msgs.append(
            {
                "id": str(100 + i),
                "timestamp": f"2026-01-01T10:00:{i:02d}+00:00",
                "content": f"{SYNTH} {i}",
                "author": author,
            }
        )
    return json.dumps({"channel": {"id": "chan", "type": "GuildTextChat"}, "messages": msgs})


def _project(parsed: ParseResult, importer: str) -> dict[str, str]:
    """Account label -> account ref of every event."""
    events = project_events(
        parsed, case_id=CASE, file_id="E1", file_sha256=SHA, importer=importer, revision=REV
    )
    out: dict[str, str] = {}
    for e in events:
        assert out.setdefault(e.account_label, e.account.account_ref) == e.account.account_ref
    return out


def test_telegram_same_name_different_from_id_is_two_accounts() -> None:
    parsed = import_telegram(
        _telegram(
            [("Sam Synth", "user1001"), ("Sam Synth", "user2002"), ("Sam Synth", "user1001")]
        ),
        source_id="t",
    )
    assert [m.speaker for m in parsed.messages] == [
        "Sam Synth (id …1001)",
        "Sam Synth (id …2002)",
        "Sam Synth (id …1001)",
    ]
    assert [m.speaker_id for m in parsed.messages] == ["user1001", "user2002", "user1001"]
    assert {len(g) for g in group_by_speaker(parsed).values()} == {1, 2}
    refs = _project(parsed, "telegram")
    assert len(refs) == 2 and len(set(refs.values())) == 2
    assert {identity_basis("telegram", m) for m in parsed.messages} == {"native_id"}


def test_discord_same_name_different_author_id_is_two_accounts() -> None:
    parsed = import_discord(
        _discord([("sam", "900000000000001234"), ("sam", "900000000000005678")]), source_id="d"
    )
    assert [m.speaker for m in parsed.messages] == ["sam (id …1234)", "sam (id …5678)"]
    refs = _project(parsed, "discord")
    assert len(set(refs.values())) == 2


def test_suffix_grows_until_ids_are_told_apart() -> None:
    parsed = import_discord(_discord([("sam", "11234"), ("sam", "21234")]), source_id="d")
    assert [m.speaker for m in parsed.messages] == ["sam (id 11234)", "sam (id 21234)"]
    parsed = import_discord(_discord([("sam", "a91234"), ("sam", "b81234")]), source_id="d")
    assert [m.speaker for m in parsed.messages] == ["sam (id …91234)", "sam (id …81234)"]
    # A short id is shown whole.
    parsed = import_discord(_discord([("sam", "12"), ("sam", "34")]), source_id="d")
    assert [m.speaker for m in parsed.messages] == ["sam (id 12)", "sam (id 34)"]


def test_no_collision_keeps_speaker_names_and_groupings() -> None:
    """Without a same-name collision the speaker sequence is exactly the display names (the
    pre-fix behaviour), including a renamed account (one id, two names stays two speakers)."""
    rows: list[tuple[str, str | None]] = [
        ("Ann", "user1"),
        ("Ben", "user2"),
        ("Ann", "user1"),
        ("Ben B", "user2"),
    ]
    for parsed in (
        import_telegram(_telegram(rows), source_id="t"),
        import_discord(_discord(rows), source_id="d"),
    ):
        assert [m.speaker for m in parsed.messages] == [r[0] for r in rows]
        assert list(group_by_speaker(parsed)) == ["Ann", "Ben", "Ben B"]


def test_without_native_id_falls_back_to_display_name_only() -> None:
    rows: list[tuple[str, str | None]] = [("Ann", None), ("Ben", None), ("Ann", None)]
    for parsed, importer in (
        (import_telegram(_telegram(rows), source_id="t"), "telegram"),
        (import_discord(_discord(rows), source_id="d"), "discord"),
    ):
        assert [m.speaker for m in parsed.messages] == ["Ann", "Ben", "Ann"]
        assert {identity_basis(importer, m) for m in parsed.messages} == {"display_name_only"}
        refs = _project(parsed, importer)
        # Label-only key: exactly the ref the pre-fix projection gave.
        assert refs == {
            label: account_ref(CASE, "E1", SHA, label).account_ref for label in ("Ann", "Ben")
        }


def test_mixed_id_and_no_id_under_one_name_are_kept_apart() -> None:
    parsed = import_telegram(_telegram([("Ann", None), ("Ann", "user4321")]), source_id="t")
    assert [m.speaker for m in parsed.messages] == ["Ann", "Ann (id …4321)"]
    events = project_events(
        parsed, case_id=CASE, file_id="E1", file_sha256=SHA, importer="telegram", revision=REV
    )
    assert [event_identity_basis(e) for e in events] == ["display_name_only", "native_id"]
    assert events[0].account.account_ref != events[1].account.account_ref


def test_suffixed_label_never_takes_an_existing_name() -> None:
    parsed = import_discord(
        _discord([("sam (id …1234)", None), ("sam", "x1234"), ("sam", "y5678")]), source_id="d"
    )
    labels = [m.speaker for m in parsed.messages]
    assert labels == ["sam (id …1234)", "sam (id x1234)", "sam (id …5678)"]
    assert len(set(labels)) == 3


def test_other_importers_keep_label_only_refs() -> None:
    wa = import_whatsapp("31/12/20, 21:41 - Ann: synthetic one\n", source_id="w")
    (e,) = project_events(
        wa, case_id=CASE, file_id="E1", file_sha256=SHA, importer="whatsapp", revision=REV
    )
    assert e.account == account_ref(CASE, "E1", SHA, "Ann")
    assert event_identity_basis(e) == "display_name_only"
    assert identity_basis("email", wa.messages[0]) == "email_address"


def test_revision_bump_changes_every_parse_revision() -> None:
    """The bump is deliberate: refs bound to the revision before the fix stop resolving, and
    the case snapshot changes, so old cursors, refs and results read as stale."""
    for importer in ("telegram", "discord", "whatsapp", "email", "json"):
        before = digest_id(
            {
                "parser_version": f"textstyle-core-ingest-1+{TOKENIZER_NAME}",
                "projection_revision": "1",
                "importer": importer,
                "mapping_sha256": None,
            }
        )
        assert parse_revision(importer, None) != before
    assert f"textstyle-core-ingest-2+{TOKENIZER_NAME}" == PARSER_VERSION
    assert PROJECTION_REVISION == "2"


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"
COLLISION = FIXTURES / "context_mixed" / "E2-crew-chat.json"


def test_committed_fixtures_keep_identical_speaker_groupings(monkeypatch: Any) -> None:
    """Every committed Telegram/Discord fixture without a same-name collision keeps exactly the
    speakers and groupings of the display-name-only parse before the fix; the one fixture
    built with a collision (RP06) is split."""
    from textstyle_core.ingest import importers

    seen = 0
    for path in sorted(FIXTURES.rglob("*.json")):
        head = path.read_text(encoding="utf-8", errors="replace")[:4000]
        fmt = importers.detect_format_from(path.name, head)
        if fmt not in ("telegram_json", "discord_json"):
            continue
        read = import_telegram if fmt == "telegram_json" else import_discord
        text = path.read_text(encoding="utf-8")
        now = read(text, source_id="x")
        with monkeypatch.context() as m:
            m.setattr(importers, "_label_same_names", tuple)
            before = read(text, source_id="x")
        if path == COLLISION:
            # RP06's fixture of two users named alike (from_id user7, user12): now two speakers.
            dana = {r.speaker for r in now.messages if r.speaker.startswith("Dana")}
            assert dana == {"Dana Reyes (id …7)", "Dana Reyes (id …12)"}
            assert {r.speaker for r in before.messages if r.speaker.startswith("Dana")} == {
                "Dana Reyes"
            }
            continue
        assert [r.speaker for r in now.messages] == [r.speaker for r in before.messages], path
        assert {k: [r.index for r in v] for k, v in group_by_speaker(now).items()} == {
            k: [r.index for r in v] for k, v in group_by_speaker(before).items()
        }
        seen += 1
    assert seen >= 10
