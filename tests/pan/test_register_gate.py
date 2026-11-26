"""RegisterGate on synthetic registers (no real text)."""

from __future__ import annotations

import pytest
from textstyle_core.quality.register import RegisterGate, window_text


def _formal(i: int) -> list[str]:
    return [
        f"Dear colleagues, regarding item {i + j}, please find the summary attached."
        for j in range(5)
    ]


def _chat(i: int) -> list[str]:
    return [f"lol ok {i + j} brb :) idk tbh" for j in range(5)]


def test_gate_flags_register_mismatch_not_same_register() -> None:
    xs = [_formal(i) for i in range(40)] + [_chat(i) for i in range(40)]
    ys = ["formal"] * 40 + ["chat"] * 40
    gate = RegisterGate(threshold=0.5).fit(xs, ys)
    same = gate.check(_formal(100), _formal(200))
    cross = gate.check(_formal(100), _chat(200))
    assert not same.mismatch and cross.mismatch
    assert (cross.known_register, cross.questioned_register) == ("formal", "chat")
    assert 0.0 <= same.distance <= cross.distance <= 1.0


def test_gate_strips_anonymisation_artefacts_and_validates() -> None:
    assert window_text(["see <DATE> @user now"]).split() == ["see", "now"]
    with pytest.raises(ValueError):
        RegisterGate().fit([["a"]], ["only-one-class"])
    with pytest.raises(RuntimeError):
        RegisterGate().check(["a"], ["b"])
