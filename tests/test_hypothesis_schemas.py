"""ER04 contract: the discipline-neutral hypothesis matrix (textstyle_core.schemas.hypotheses).

Synthetic only. The refs here are made up and never resolved: the contract checks shape and
internal consistency; resolving refs against a case is the API's job.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError
from textstyle_core.schemas.hypotheses import HypothesisMatrix

CASE = "a" * 32


def _ref(file_id: str, locator: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": CASE,
        "file_id": file_id,
        "file_sha256": "0" * 64,
        "parse_revision": "1" * 32,
        "locator": locator,
    }


def _matrix(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "case_id": CASE,
        "matrix_id": "b" * 32,
        "question": "Which of two readings explains the gap?",
        "hypotheses": [
            {"hypothesis_id": "H1", "statement": "Reading one."},
            {"hypothesis_id": "H2", "statement": "Reading two."},
        ],
        "observations": [
            {
                "observation_id": "O1",
                "statement": "Seen in a video frame.",
                "status": "observed",
                "role": "shared",
                "expectations": [
                    {"hypothesis_id": "H1", "expectation": "expected"},
                    {"hypothesis_id": "H2", "expectation": "expected"},
                ],
                "sources": [
                    _ref(
                        "E3",
                        {
                            "kind": "video_frame",
                            "stream_index": 0,
                            "pts": 9000,
                            "time_base_num": 1,
                            "time_base_den": 90000,
                        },
                    )
                ],
            },
            {
                "observation_id": "O2",
                "statement": "Heard in an audio range.",
                "status": "predicted",
                "role": "discriminating",
                "expectations": [
                    {"hypothesis_id": "H1", "expectation": "expected"},
                    {"hypothesis_id": "H2", "expectation": "indifferent"},
                ],
                "sources": [
                    _ref(
                        "E4",
                        {
                            "kind": "audio_range",
                            "stream_index": 0,
                            "sample_start": 0,
                            "sample_end": 48000,
                            "sample_rate": 48000,
                        },
                    )
                ],
            },
        ],
        "tests": [
            {
                "test_id": "T1",
                "statement": "A check not yet run.",
                "status": "pending",
                "hypothesis_ids": ["H1", "H2"],
                "expected_outcomes": [{"hypothesis_id": "H1", "outcome": "Outcome one."}],
            }
        ],
        "uncertainties": [
            {"uncertainty_id": "U1", "statement": "An assumption.", "applies_to": ["H2", "T1"]}
        ],
    }
    base.update(over)
    return base


def test_matrix_holds_any_evidence_kind_and_round_trips() -> None:
    m = HypothesisMatrix.model_validate(_matrix())
    assert m.observation_class == "examiner_assertion"
    assert m.schema_version == "hypothesis-matrix-v1"
    assert [r.locator.kind for r in m.sources()] == ["video_frame", "audio_range"]
    again = HypothesisMatrix.model_validate(m.model_dump(mode="json"))
    assert again == m


def test_an_observation_without_an_assessed_hypothesis_can_be_unassigned() -> None:
    obs = {
        "observation_id": "O1",
        "statement": "Not yet related to any hypothesis.",
        "status": "observed",
        "role": "unassigned",
    }
    m = HypothesisMatrix.model_validate(_matrix(observations=[obs]))
    assert m.observations[0].expectations == ()


@pytest.mark.parametrize(
    "observations_role",
    [("O1", "discriminating"), ("O2", "shared")],
)
def test_role_must_match_the_stated_expectations(observations_role: tuple[str, str]) -> None:
    oid, role = observations_role
    body = _matrix()
    for o in body["observations"]:
        if o["observation_id"] == oid:
            o["role"] = role
    with pytest.raises(ValidationError, match=f"{oid} is {role}"):
        HypothesisMatrix.model_validate(body)


def test_shared_needs_two_hypotheses() -> None:
    body = _matrix()
    body["observations"][0]["expectations"] = body["observations"][0]["expectations"][:1]
    with pytest.raises(ValidationError, match="O1 is shared"):
        HypothesisMatrix.model_validate(body)


def test_refs_of_another_case_are_refused() -> None:
    body = _matrix()
    body["observations"][0]["sources"][0]["case_id"] = "c" * 32
    with pytest.raises(ValidationError, match="another case"):
        HypothesisMatrix.model_validate(body)


def test_entries_are_frozen() -> None:
    m = HypothesisMatrix.model_validate(_matrix())
    with pytest.raises(ValidationError):
        m.hypotheses[0].statement = "changed"  # type: ignore[misc]
