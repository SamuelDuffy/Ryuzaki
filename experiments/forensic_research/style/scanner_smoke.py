"""Read-only smoke of an explicitly selected Phase 04 core checkout."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from textstyle_core import style_change
from textstyle_core.schemas.evidence import (
    AccountRef,
    EvidenceEvent,
    MessageRef,
    TextEligibility,
    Timestamp,
)
from textstyle_core.schemas.style_change import StyleChangeSelection

START = datetime(2026, 1, 1, tzinfo=UTC)
ACCOUNT = AccountRef(account_ref="a" * 32, namespace_kind="exhibit", namespace="exhibit:E1")
LEADS = ("red", "blue", "amber", "green", "white", "silver", "orange", "gold")
TAILS = ("dock", "pier", "tower", "gate", "bridge", "harbour", "jetty", "beacon")


def sample(mode):
    events = []
    for index in range(320 if mode != "sparse" else 20):
        left, right = LEADS[index % 8], TAILS[(index // 8) % 8]
        suffix = ("today", "now", "again", "soon", "later")[index // 64]
        text = f"I can send the {left} note and check the {right} {suffix}."
        if index >= 220 and mode == "register":
            text = f"Please acknowledge receipt of the {left} dispatch for {right} review {suffix}."
        if index >= 220 and mode == "format":
            text = f"I CAN SEND THE {left} NOTE! AND CHECK THE {right} {suffix}!!"
        offset = 180 if mode == "gap" and index >= 145 else 0
        minute = 2 * index if mode == "schedule" and index >= 140 else index
        event = EvidenceEvent(
            ref=MessageRef(
                case_id="d" * 32,
                file_id="E1",
                file_sha256="b" * 64,
                parse_revision="c" * 32,
                row_index=index,
            ),
            importer="discord",
            evidence_kind="chat_message",
            account=ACCOUNT,
            account_label="harbour-desk",
            timestamp=Timestamp(
                utc=START + timedelta(days=offset, minutes=minute), status="explicit"
            ),
            text=TextEligibility(eligible=True),
        )
        events.append((event, text))
    return events


def main():
    selection = StyleChangeSelection(
        account_ref=ACCOUNT.account_ref,
        file_id="E1",
        start_utc=START,
        reference_end_utc=START + timedelta(minutes=140),
        end_utc=START + timedelta(days=365),
    )
    output = {}
    for mode in ("stable", "schedule", "register", "format", "gap", "sparse"):
        result = style_change.scan(
            sample(mode),
            selection,
            importer="discord",
            file_sha256="b" * 64,
            parse_revision="c" * 32,
        )
        output[mode] = {
            "outcome": result.outcome,
            "abstentions": result.abstentions,
            "score": result.scan_value,
            "counts": result.counts.model_dump(),
        }
    assert output["stable"]["score"] is not None
    assert output["stable"]["score"] == output["schedule"]["score"]
    assert output["sparse"]["score"] is None
    print(
        json.dumps(
            {
                "scanner_sha256": hashlib.sha256(
                    Path(style_change.__file__).read_bytes()
                ).hexdigest(),
                "controls": output,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
