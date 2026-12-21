"""Gap 9 rules: scope digest binding, source comparison and the nearest-rank quantile."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError
from ryuzaki_core.job_specs import compare_sources, nearest_rank
from ryuzaki_core.schemas.job_specs import JobApproval, JobScope, JobSource, JobSpec

A = JobSource(name="a.txt", size=3, sha256="a" * 64)
B = JobSource(name="b.txt", size=4, sha256="b" * 64)
CASE = "0" * 32
NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _scope(*sources: JobSource) -> JobScope:
    return JobScope(case_id=CASE, request_id="R1", sources=sources)


def test_digest_is_canonical_and_binds_every_field() -> None:
    assert _scope(A, B).digest() == _scope(A, B).digest()
    assert _scope(A, B).digest() != _scope(B, A).digest()
    other = JobScope(case_id=CASE, request_id="R2", sources=(A, B))
    assert other.digest() != _scope(A, B).digest()


def test_spec_rejects_a_foreign_digest_or_approval() -> None:
    scope = _scope(A)
    with pytest.raises(ValidationError):
        JobSpec(
            spec_id="J1",
            scope=scope,
            scope_digest="c" * 64,
            submitted_at=NOW,
            submitted_by_role="examiner",
        )
    with pytest.raises(ValidationError):
        JobSpec(
            spec_id="J1",
            scope=scope,
            scope_digest=scope.digest(),
            submitted_at=NOW,
            submitted_by_role="examiner",
            approval=JobApproval(at=NOW, role="lab_manager", scope_digest="c" * 64),
        )


@pytest.mark.parametrize("name", [".", "..", "dir/a.txt", "a\\b", "a\nb", ""])
def test_source_names_are_flat(name: str) -> None:
    with pytest.raises(ValidationError):
        JobSource(name=name, size=1, sha256="a" * 64)


def test_compare_sources() -> None:
    scope = _scope(A, B)
    assert compare_sources(scope, [A, B, JobSource(name="extra", size=1, sha256="d" * 64)]) is None
    assert compare_sources(scope, [A]) == ("source_missing", 1)
    changed = JobSource(name="a.txt", size=3, sha256="e" * 64)
    assert compare_sources(scope, [changed]) == ("source_changed", 2)
    assert compare_sources(scope, [changed, B]) == ("source_changed", 1)


def test_nearest_rank() -> None:
    assert nearest_rank([2.0, 4.0, 6.0], 0.5) == 4.0
    assert nearest_rank([float(i) for i in range(1, 21)], 0.95) == 19.0
    with pytest.raises(ValueError):
        nearest_rank([], 0.5)
