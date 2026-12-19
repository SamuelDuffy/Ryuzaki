"""Wire types of the BT01 follow-up routes (experimental): clock fits with an optional drift
model, saved per-device clock declarations, and their use under an explicit policy. The payload
contracts live in ryuzaki_core.schemas.clock_fit; these are only the request and response
envelopes."""

from __future__ import annotations

from typing import Literal

from pydantic import Field
from ryuzaki_core.schemas import CaseSnapshot
from ryuzaki_core.schemas.clock_fit import (
    ClockDeclarationBody,
    ClockFitResult,
    ClockFitSettings,
    SavedClockDeclaration,
)

from .transport import DeviceLogSourceStatus, _In, _Out

ClockPolicy = Literal["latest_saved"]
"""How saved declarations are used: `latest_saved` = the latest version of each device's
declaration. There is no default; a caller that wants none asks for none."""


class ClockFitRequest(ClockFitSettings):
    """Examiner declarations for one fit, pinned to a snapshot. Nothing is matched
    automatically."""

    snapshot_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class CaseClockFitResponse(_Out):
    """A `clock_reconciliation` revision-2 result (`clocks-v2`, experimental) over the case's
    device logs."""

    snapshot: CaseSnapshot
    sources: list[DeviceLogSourceStatus]
    result: ClockFitResult


class ClockDeclarationSaveRequest(_In):
    """Save the next version of one device's clock declaration. Every ref must resolve in the
    case as it is now (`snapshot_id` pins it)."""

    snapshot_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    declaration: ClockDeclarationBody


class ClockDeclarationSaved(_Out):
    """`created` is false when the body equals the device's latest version, which is returned
    unchanged (no new version)."""

    declaration: SavedClockDeclaration
    created: bool


class ClockDeclarationList(_Out):
    """Every saved version, by device (exhibit order) then newest version first."""

    declarations: list[SavedClockDeclaration]


class DeclaredClockItem(_Out):
    """One device's declaration under the policy: `applied` with its fit, or `unavailable`
    with a fixed reason code (the logs it names changed, were removed or cannot be read)."""

    declaration: SavedClockDeclaration
    status: Literal["applied", "unavailable"]
    reason: str | None = None
    result: ClockFitResult | None = None


class CaseDeclaredClocksResponse(_Out):
    """Saved declarations applied under `policy`, one fit per device, over the current
    snapshot. Counts elsewhere never change: these are experimental intervals only."""

    snapshot: CaseSnapshot
    policy: ClockPolicy
    sources: list[DeviceLogSourceStatus]
    items: list[DeclaredClockItem]
