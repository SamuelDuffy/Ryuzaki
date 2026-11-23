"""W1-I unit tests: state machine, error classes, idempotency, backoff (no AWS needed)."""

from __future__ import annotations

import itertools
import random
from typing import Any

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from pydantic import ValidationError
from textstyle_core.schemas import Corpus
from textstyle_workers.config import WorkerConfig
from textstyle_workers.errors import FailureClass, PermanentError, TransientError, classify
from textstyle_workers.jobs import idempotency_record_id, request_fingerprint
from textstyle_workers.mock_scorer import SleepingMockScorer
from textstyle_workers.processor import backoff_seconds, build_report, quality_of
from textstyle_workers.states import (
    ALLOWED,
    IN_PROGRESS,
    LEASABLE,
    TERMINAL,
    JobStatus,
    can_transition,
)
from textstyle_workers.storage import report_key

HAPPY_PATH = [
    JobStatus.CREATED,
    JobStatus.UPLOADED,
    JobStatus.QUEUED,
    JobStatus.VALIDATING,
    JobStatus.PREPROCESSING,
    JobStatus.ENCODING,
    JobStatus.SCORING,
    JobStatus.REPORTING,
    JobStatus.COMPLETED,
]


def _client_error(code: str, status: int = 400) -> ClientError:
    response: Any = {
        "Error": {"Code": code, "Message": "secret text"},
        "ResponseMetadata": {"HTTPStatusCode": status},
    }
    return ClientError(response, "Op")


# ---- state machine -------------------------------------------------------------------


def test_happy_path_is_legal() -> None:
    for a, b in itertools.pairwise(HAPPY_PATH):
        assert can_transition(a, b), (a, b)


def test_terminal_states_have_no_exits() -> None:
    for status in TERMINAL:
        assert ALLOWED[status] == frozenset()
        for target in JobStatus:
            assert not can_transition(status, target)


def test_cannot_skip_stages() -> None:
    assert not can_transition(JobStatus.QUEUED, JobStatus.COMPLETED)
    assert not can_transition(JobStatus.CREATED, JobStatus.VALIDATING)
    assert not can_transition(JobStatus.ENCODING, JobStatus.COMPLETED)
    assert not can_transition(JobStatus.SCORING, JobStatus.INCONCLUSIVE)


def test_every_live_state_can_fail_cancel_or_expire() -> None:
    for status in set(JobStatus) - TERMINAL:
        for target in (
            JobStatus.FAILED_PERMANENT,
            JobStatus.FAILED_RETRY_EXHAUSTED,
            JobStatus.CANCELLED,
            JobStatus.EXPIRED,
        ):
            assert can_transition(status, target)


def test_in_progress_can_be_released_or_restarted() -> None:
    for status in IN_PROGRESS:
        assert can_transition(status, JobStatus.QUEUED)
        assert can_transition(status, JobStatus.VALIDATING)
    assert JobStatus.QUEUED in LEASABLE
    assert not (LEASABLE & TERMINAL)


def test_insufficient_input_short_circuit() -> None:
    assert can_transition(JobStatus.PREPROCESSING, JobStatus.REPORTING)
    assert can_transition(JobStatus.REPORTING, JobStatus.INCONCLUSIVE)


# ---- error classes ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "status", "expected"),
    [
        ("ThrottlingException", 400, FailureClass.TRANSIENT),
        ("ProvisionedThroughputExceededException", 400, FailureClass.TRANSIENT),
        ("SlowDown", 503, FailureClass.TRANSIENT),
        ("Whatever", 503, FailureClass.TRANSIENT),
        ("TooMany", 429, FailureClass.TRANSIENT),
        ("NoSuchKey", 404, FailureClass.PERMANENT),
        ("AccessDenied", 403, FailureClass.PERMANENT),
        ("SomethingOdd", 400, FailureClass.UNKNOWN),
    ],
)
def test_classify_aws(code: str, status: int, expected: FailureClass) -> None:
    failure, safe_code = classify(_client_error(code, status))
    assert failure is expected
    assert "secret" not in safe_code


def test_classify_network_timeout_is_transient() -> None:
    exc = ReadTimeoutError(endpoint_url="http://localhost")
    assert classify(exc)[0] is FailureClass.TRANSIENT


def test_classify_validation_error_hides_input() -> None:
    with pytest.raises(ValidationError) as info:
        Corpus.model_validate_json('{"corpus_id": "c", "author_slot": "Z", "secret": "PRIVATE"}')
    failure, code = classify(info.value)
    assert (failure, code) == (FailureClass.PERMANENT, "invalid_input")


def test_explicit_error_classes() -> None:
    assert classify(TransientError("model_503")) == (FailureClass.TRANSIENT, "model_503")
    assert classify(PermanentError("bad")) == (FailureClass.PERMANENT, "bad")
    assert classify(RuntimeError("PRIVATE"))[1] == "unhandled_RuntimeError"


# ---- idempotency / determinism ---------------------------------------------------------


def test_idempotency_record_id_is_stable_hashed_and_owner_scoped() -> None:
    a = idempotency_record_id("owner-1", "key-123")
    assert a == idempotency_record_id("owner-1", "key-123")
    assert a != idempotency_record_id("owner-2", "key-123")
    assert "key-123" not in a and a.startswith("idem#")


def test_fingerprint_distinguishes_requests() -> None:
    assert request_fingerprint("a", "b") != request_fingerprint("b", "a")


def test_report_key_is_deterministic() -> None:
    assert report_key("o", "j") == report_key("o", "j")
    assert report_key("o", "j").startswith("reports/o/j/")


def test_backoff_is_bounded() -> None:
    rng = random.Random(0)
    for n in range(1, 30):
        delay = backoff_seconds(n, base_s=5, cap_s=60, rng=rng)
        assert 0 <= delay <= 60
    assert backoff_seconds(1, base_s=0, cap_s=60, rng=rng) == 0


def test_config_rejects_lease_longer_than_visibility() -> None:
    env = {"QUEUE_URL": "q", "TABLE_NAME": "t", "BUCKET_NAME": "b"}
    assert WorkerConfig.from_env(env).max_inflight == 2
    with pytest.raises(ValueError):
        WorkerConfig.from_env({**env, "LEASE_SECONDS": "400", "VISIBILITY_TIMEOUT_S": "300"})


def test_report_without_decision_policy_is_inconclusive() -> None:
    corpus = Corpus.model_validate(
        {"corpus_id": "c", "author_slot": "A", "messages": [], "source_dataset": "synthetic"}
    )
    q = quality_of(corpus, min_messages=1)
    assert not q.sufficient
    report = build_report(q, q, [])
    assert report.decision == "INCONCLUSIVE"
    assert report.abstention_reason == "insufficient_input"
    assert report.calibrated_score is None


def test_mock_scorer_produces_no_number() -> None:
    corpus = Corpus.model_validate(
        {"corpus_id": "c", "author_slot": "A", "messages": [], "source_dataset": "synthetic"}
    )
    score = SleepingMockScorer(delay_s=0).score(corpus, corpus)
    assert score.raw_score is None
