"""ER09: upstream source counting (pure) and the dependency contracts."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from textstyle_core.dependencies import upstream_sources
from textstyle_core.schemas.dependencies import RelationBasis, SourceCount


def _key(n: str) -> tuple[int, str]:
    return int(n.split(":")[0][1:]), n


def test_two_derivatives_resolve_to_one_source_and_unrelated_stays() -> None:
    nodes = ["E1", "E2", "E3", "E4"]
    got = upstream_sources(nodes, [("E2", "E1"), ("E3", "E1")], _key)
    assert got == {"E1": ("E1",), "E2": ("E1",), "E3": ("E1",), "E4": ("E4",)}


def test_chains_duplicates_and_composites() -> None:
    nodes = ["E1", "E2", "E3", "E4", "E5", "E5:d:x"]
    edges = [
        ("E3", "E2"),  # E3 <- E2 <- E1: a chain
        ("E2", "E1"),
        ("E4", "E5"),  # E4 and E5 identical: one source, named by the smaller
        ("E5", "E4"),
        ("E5:d:x", "E5"),  # a derivative of a duplicate
    ]
    got = upstream_sources(nodes, edges, _key)
    assert got["E3"] == ("E1",)
    assert got["E5"] == got["E4"] == got["E5:d:x"] == ("E4",)
    composite = upstream_sources(["E1", "E2", "E3"], [("E3", "E1"), ("E3", "E2")], _key)
    assert composite["E3"] == ("E1", "E2")  # derived from two: both sources, never merged


def test_a_loop_through_duplicates_is_one_source() -> None:
    # E1 <- E2, E2 == E3, E3 <- E1 would loop: the loop is one source.
    edges = [("E2", "E1"), ("E2", "E3"), ("E3", "E2"), ("E1", "E3")]
    got = upstream_sources(["E1", "E2", "E3", "E4"], edges, _key)
    assert got["E1"] == got["E2"] == got["E3"] == ("E1",)
    assert got["E4"] == ("E4",)


def test_unknown_nodes_and_self_edges_are_ignored() -> None:
    got = upstream_sources(["E1", "E2"], [("E1", "E1"), ("E2", "E9")], _key)
    assert got == {"E1": ("E1",), "E2": ("E2",)}


def test_basis_must_name_its_method_or_declaration() -> None:
    with pytest.raises(ValidationError):
        RelationBasis(kind="computed", observation_class="observed_fact")
    with pytest.raises(ValidationError):
        RelationBasis(
            kind="examiner_declared",
            observation_class="observed_fact",
            declaration_id="0" * 32,
            declared_basis="other",
        )
    with pytest.raises(ValidationError):
        SourceCount(
            basis="computed_only",
            n_exhibits=2,
            n_distinct_sources=3,
            relations_used=(),
            n_declarations_used=0,
        )
