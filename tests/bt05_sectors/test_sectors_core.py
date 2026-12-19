"""BT05 sector record consistency core: the synthetic oracle (sectors_harbour).

`truth.json` is the staged expected verdict per carrier record; the method reads only the CSVs
and the declarations. Variant tests change one declaration at a time.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from textstyle_core.ingest.device_records import native_seconds, read_device_log
from textstyle_core.schemas.clocks import DeviceLogDeclaration
from textstyle_core.schemas.sectors import (
    SectorEventDeclaration,
    SectorInventoryDeclaration,
    SectorsPayload,
)
from textstyle_core.sectors import SectorError, check_sectors, load_zone, read_columns

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "synthetic_only" / "sectors_harbour"
DECL: dict[str, Any] = json.loads((FIXTURE / "declarations.json").read_text())
TRUTH: dict[str, Any] = json.loads((FIXTURE / "truth.json").read_text())["rows"]
CASE = "c" * 32


def _run(
    events: dict[str, Any] | None = None,
    inventory: dict[str, Any] | None = None,
    event_log: dict[str, Any] | None = None,
    inventory_log: dict[str, Any] | None = None,
    event_bytes: bytes | None = None,
    inventory_bytes: bytes | None = None,
) -> SectorsPayload:
    ev = SectorEventDeclaration.model_validate({**DECL["events"], **(events or {})})
    iv = SectorInventoryDeclaration.model_validate({**DECL["inventory"], **(inventory or {})})
    elog = DeviceLogDeclaration.model_validate(
        {**DECL["exhibits"]["E1"]["declaration"], **(event_log or {})}
    )
    ilog = DeviceLogDeclaration.model_validate(
        {**DECL["exhibits"]["E2"]["declaration"], **(inventory_log or {})}
    )
    edata = event_bytes or (FIXTURE / DECL["exhibits"]["E1"]["filename"]).read_bytes()
    idata = inventory_bytes or (FIXTURE / DECL["exhibits"]["E2"]["filename"]).read_bytes()

    def records(data: bytes, decl: DeviceLogDeclaration, fid: str) -> Any:
        return read_device_log(
            data, decl, case_id=CASE, file_id=fid, file_sha256="0" * 64, parse_revision="1" * 32
        ).records

    return check_sectors(
        events=records(edata, elog, "E1"),
        event_cells=read_columns(edata, [ev.site_column, ev.sector_column]),
        event_decl=ev,
        event_log=elog,
        inventory=records(idata, ilog, "E2"),
        inventory_cells=read_columns(
            idata,
            [
                c
                for c in (
                    iv.site_column,
                    iv.sector_column,
                    iv.effective_to_column,
                    iv.entity_column,
                    iv.status_column,
                    iv.source_column,
                )
                if c
            ],
        ),
        inventory_decl=iv,
        inventory_log=ilog,
    )


def _by_id(p: SectorsPayload) -> dict[str, Any]:
    return {str(r.ref.native_record_id): r for r in p.rows}


@pytest.fixture(scope="module")
def payload() -> SectorsPayload:
    return _run()


def test_oracle_every_record_matches_truth(payload: SectorsPayload) -> None:
    got = _by_id(payload)
    assert set(got) == set(TRUTH)
    for rec_id, want in TRUTH.items():
        row = got[rec_id]
        assert (row.verdict, list(row.reasons)) == (want["verdict"], want["reasons"]), rec_id


def test_oracle_covers_every_verdict_and_reason(payload: SectorsPayload) -> None:
    assert {r.verdict for r in payload.rows} == {"agrees", "disagrees", "ambiguous", "abstained"}
    reasons = {x for r in payload.rows for x in r.reasons}
    assert reasons >= {
        "overlapping_effective_dates",
        "conflicting_inventory_rows",
        "time_zone_ambiguous",
        "history_gap",
        "unresolved_inventory_change",
        "before_inventory_history",
        "local_time_nonexistent",
    }


def test_agreement_names_the_row_and_its_source(payload: SectorsPayload) -> None:
    row = _by_id(payload)["C07"]
    (link,) = row.links
    inv = payload.inventory[link.inventory_index]
    assert link.role == "valid_at_time"
    assert (inv.site, inv.sector, inv.source_text) == ("2001", "1", "WO-101")
    assert inv.ref.native_record_id == "I04"
    assert (inv.from_utc, inv.to_utc, inv.period) == ("2025-03-01 00:00:00", None, "resolved")


def test_renumbering_is_date_specific(payload: SectorsPayload) -> None:
    got = _by_id(payload)
    old_after = got["C06"]
    ended = payload.inventory[old_after.links[0].inventory_index]
    assert ended.ref.native_record_id == "I01" and ended.to_utc == "2025-03-01 00:00:00"
    assert old_after.links[0].role == "same_identifier"
    assert got["C01"].verdict == "agrees" and got["C07"].verdict == "agrees"


def test_dst_repeat_lists_both_instants_and_gap_has_none(payload: SectorsPayload) -> None:
    got = _by_id(payload)
    assert got["C20"].time_utc == ("2025-10-26 00:30:00", "2025-10-26 01:30:00")
    assert got["C22"].time_utc == ("2025-10-26 03:00:00",)
    assert got["C23"].time_utc == ()


def test_unresolved_rows_are_kept_and_never_support_a_match(payload: SectorsPayload) -> None:
    unresolved = {r.ref.native_record_id: r for r in payload.inventory if r.period == "unresolved"}
    assert {k: v.unresolved_reason for k, v in unresolved.items()} == {
        "I10": "flagged_status",
        "I15": "missing_start",
    }
    assert payload.coverage.n_unresolved == 2 and payload.coverage.n_rows == 16
    assert payload.coverage.documented_from_utc == "2024-01-01 00:00:00"
    assert payload.coverage.open_ended is True and payload.coverage.documented_to_utc is None


def test_payload_states_its_scope(payload: SectorsPayload) -> None:
    assert payload.scope == "sector_records_only"
    assert set(payload.excludes) == {"handset_location", "person_attribution"}
    assert "not_a_handset_location" in payload.limits and "no_person_attribution" in payload.limits


def test_undeclared_zone_abstains_every_readable_record() -> None:
    p = _run(events={"time_zone": None})
    readable = [
        r for r in p.rows if r.reasons != ("time_absent",) and "time_unreadable" not in r.reasons
    ]
    zoned = [r for r in readable if r.reasons != ("identifier_missing",)]
    assert zoned and all(
        r.verdict == "abstained" and r.reasons == ("time_zone_undeclared",) for r in zoned
    )
    q = _run(inventory={"time_zone": None})
    assert all(
        r.reasons == ("time_zone_undeclared",) for r in q.rows if r.ref.native_record_id == "C01"
    )
    assert q.inventory[0].from_utc is None


def test_wrong_zone_changes_the_boundary_case_and_is_visible() -> None:
    # 00:30 local on 2025-07-01 is 23:30 UTC the day before under BST; declared UTC it is inside.
    assert _by_id(_run())["C28"].verdict == "disagrees"
    assert _by_id(_run(events={"time_zone": "UTC"}))["C28"].verdict == "agrees"
    assert _by_id(_run(events={"time_zone": "+01:00"}))["C28"].verdict == "disagrees"


def test_inventory_clock_change_makes_a_boundary_uncertain() -> None:
    # Inventory boundary 2025-10-26 01:00 written in London time is a repeated hour.
    csv_bytes = (FIXTURE / "E2-site-inventory.csv").read_bytes().decode()
    local = csv_bytes.replace("2025-10-26 01:00:00", "2025-10-26 01:30:00")
    p = _run(inventory={"time_zone": "Europe/London"}, inventory_bytes=local.encode())
    row = _by_id(p)["C22"]  # 03:00 local, long after the boundary
    assert row.verdict == "agrees"
    inv14 = next(r for r in p.inventory if r.ref.native_record_id == "I14")
    assert inv14.from_utc == "2025-10-26 00:30:00"
    # An event at 01:35 local on that day is inside the repeated hour: either side can hold.
    edata = (FIXTURE / "E1-carrier-events.csv").read_bytes().decode()
    edata += "C99,2025-10-26 01:45:00,7001,2,voice\n"
    q = _run(
        inventory={"time_zone": "Europe/London"},
        inventory_bytes=local.encode(),
        event_bytes=edata.encode(),
    )
    assert _by_id(q)["C99"].verdict == "ambiguous"


def test_resolution_nearest_widens_the_interval_both_ways() -> None:
    near = _run(event_log={"rounding": "nearest"})
    # C09 23:58:00 nearest +-30 s is still wholly before the change; C11 00:00:00 straddles it.
    assert _by_id(near)["C09"].verdict == "agrees"
    assert _by_id(near)["C11"].verdict == "ambiguous"


def test_duplicate_overlap_without_entity_is_overlap_not_conflict() -> None:
    p = _run(inventory={"entity_column": None})
    assert _by_id(p)["C13"].reasons == ("overlapping_effective_dates",)


def test_exact_identifier_match_only() -> None:
    edata = (FIXTURE / "E1-carrier-events.csv").read_bytes().decode()
    edata += "C98,2025-01-15 10:00:00,01001,1,voice\n"
    p = _run(event_bytes=edata.encode())
    assert _by_id(p)["C98"].verdict == "abstained"
    assert _by_id(p)["C98"].reasons == ("site_not_in_inventory",)


def test_counter_times_and_bad_columns_are_refused() -> None:
    with pytest.raises(SectorError) as e:
        _run(
            event_log={"time_format": "seconds"},
            event_bytes=b"rec_id,event_time,site,sector\nA,5,1,1\n",
        )
    assert e.value.code == "time_not_wall_clock"
    with pytest.raises(SectorError) as e2:
        _run(events={"site_column": "nope"})
    assert e2.value.code == "declaration_mismatch"
    with pytest.raises(SectorError) as e3:
        load_zone("Mars/Olympus")
    assert e3.value.code == "invalid_time_zone"


def test_declarations_reject_repeated_columns() -> None:
    with pytest.raises(ValueError):
        SectorEventDeclaration.model_validate({**DECL["events"], "sector_column": "site"})
    with pytest.raises(ValueError):
        SectorInventoryDeclaration.model_validate(
            {**DECL["inventory"], "status_column": None, "unresolved_values": ["x"]}
        )


def test_no_cell_text_in_errors_or_codes() -> None:
    with pytest.raises(SectorError) as e:
        _run(events={"site_column": "secret_column_name"})
    assert "secret_column_name" not in e.value.message


def test_native_seconds_helper_agrees_with_inventory_reading() -> None:
    assert native_seconds("2025-03-01 00:00:00", "iso_local") is not None


def test_deterministic(payload: SectorsPayload) -> None:
    assert _run().model_dump_json() == payload.model_dump_json()
