"""Decision policy gates: register mismatch and possible AI-assisted text force INCONCLUSIVE."""

from __future__ import annotations

from textstyle_core.decision import DecisionPolicy

POLICY = DecisionPolicy(
    support_log10_lr=1.0,
    inconsistent_log10_lr=-1.0,
    min_questioned_messages=5,
    min_known_messages=1,
    max_fpr=0.05,
    max_fnr=0.05,
    population="synthetic",
)


def test_gates_override_scores_and_default_is_unchanged() -> None:
    assert POLICY.decide(3.0, 10, 10) == ("SUPPORTS", None)
    assert POLICY.decide(-3.0, 10, 10) == ("INCONSISTENT", None)
    assert POLICY.decide(3.0, 10, 10, register_mismatch=True) == (
        "INCONCLUSIVE",
        "register_mismatch",
    )
    assert POLICY.decide(-3.0, 10, 10, ai_assisted=True) == (
        "INCONCLUSIVE",
        "possible_ai_assisted_text",
    )
    # Quantity gates still come first.
    assert POLICY.decide(3.0, 2, 10, register_mismatch=True)[1] == "insufficient_questioned_text"
