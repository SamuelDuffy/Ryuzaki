"""The textstyle -> ryuzaki rename keeps old saved things working (docs/notes/rename-to-ryuzaki.md).

Pickled profiles name `textstyle_core.*` / `textstyle_eval.*` classes, committed experiment
configs and run records name `packages/eval/textstyle_eval/datasets/configs/*`, and recorded
version strings keep their old spelling. Excluded from scripts/rename_to_ryuzaki.py on purpose.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import pickle
from pathlib import Path
from typing import Any

import pytest
import ryuzaki_core.calibration
import ryuzaki_core.decision
import ryuzaki_eval.fusion_run
from ryuzaki_api.settings import UNPINNED_BUILD_PREFIX
from ryuzaki_core._legacy import migrate_legacy_env
from ryuzaki_core.ingest.version import PARSER_VERSION
from ryuzaki_eval.runner.config import load_run_config

ROOT = Path(__file__).resolve().parents[1]
DEPLOYED = ROOT / "data/models/profile-luar-bac18e3a.pkl"  # local only (data/ is gitignored)


def _legacy_pickle(obj: object) -> bytes:
    """Pickle `obj` as a pre-rename build would have: protocol 2 writes module paths as text
    (GLOBAL opcodes), so the module prefix can be swapped without breaking lengths."""
    raw = pickle.dumps(obj, protocol=2)
    for package in (b"core.", b"eval."):
        raw = raw.replace(b"cryuzaki_" + package, b"ctextstyle_" + package)
    assert b"ryuzaki_" not in raw
    return raw


def test_legacy_pickled_classes_resolve_to_the_renamed_classes() -> None:
    classes = [
        ryuzaki_core.calibration.ScoreCalibrator,
        ryuzaki_core.decision.DecisionPolicy,
        ryuzaki_eval.fusion_run.FittedPolicy,
    ]
    loaded = pickle.loads(_legacy_pickle(classes))
    assert all(a is b for a, b in zip(loaded, classes, strict=True))


def test_legacy_import_is_the_same_module_object() -> None:
    legacy = importlib.import_module("textstyle_core.decision")
    assert legacy is ryuzaki_core.decision
    assert legacy.__spec__ is not None and legacy.__spec__.name == "ryuzaki_core.decision"
    assert importlib.import_module("textstyle_eval.fusion_run") is ryuzaki_eval.fusion_run
    assert importlib.import_module("textstyle_api.settings").UNPINNED_BUILD_PREFIX == (
        UNPINNED_BUILD_PREFIX
    )


def _types(obj: Any, seen: set[int] | None = None) -> set[type]:
    seen = set() if seen is None else seen
    if id(obj) in seen:
        return set()
    seen.add(id(obj))
    found = {type(obj)}
    children: list[Any] = []
    if isinstance(obj, dict):
        children = list(obj.values())
    elif isinstance(obj, list | tuple):
        children = list(obj)
    elif hasattr(obj, "__dict__"):
        children = list(vars(obj).values())
    for child in children:
        found |= _types(child, seen)
    return found


@pytest.mark.skipif(not DEPLOYED.exists(), reason="deployed profile not present (data/)")
def test_deployed_profile_pickle_loads() -> None:
    raw = DEPLOYED.read_bytes()
    assert b"textstyle_core." in raw  # built before the rename
    bundle = pickle.loads(raw)
    packages = {"ryuzaki_core", "ryuzaki_eval", "textstyle_core", "textstyle_eval"}
    ours = {t for t in _types(bundle) if t.__module__.split(".")[0] in packages}
    assert ours, "the bundle holds no project classes"
    assert all(t.__module__.startswith(("ryuzaki_core.", "ryuzaki_eval.")) for t in ours)


def test_committed_experiment_config_paths_still_resolve() -> None:
    cfg = load_run_config(ROOT / "experiments/configs/smoke_synthetic.yaml")
    assert str(cfg.dataset_config).startswith("packages/eval/textstyle_eval/")
    assert (ROOT / cfg.dataset_config).is_file()


def test_committed_profile_metadata_and_recorded_versions_keep_old_values() -> None:
    meta = json.loads((ROOT / "artifacts/models/profile-luar-bac18e3a.json").read_text())
    assert meta  # committed artifact still readable as-is
    # Version strings are recorded in saved cases and manifests: not renamed.
    assert PARSER_VERSION.startswith("textstyle-core-ingest-")
    assert UNPINNED_BUILD_PREFIX == "textstyle-api "


def test_legacy_env_names_migrate_without_logging_values(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    secret = "value-that-must-not-be-logged"
    monkeypatch.setenv("TEXTSTYLE_CASES_DIR", secret)
    monkeypatch.delenv("RYUZAKI_CASES_DIR", raising=False)
    monkeypatch.setenv("TEXTSTYLE_AUDIT_LOG", "legacy-audit-value")
    monkeypatch.setenv("RYUZAKI_AUDIT_LOG", "new")
    with caplog.at_level(logging.WARNING, logger="ryuzaki_core.legacy"):
        migrate_legacy_env()
    assert os.environ["RYUZAKI_CASES_DIR"] == secret
    assert os.environ["RYUZAKI_AUDIT_LOG"] == "new"  # an explicit new name wins
    assert "TEXTSTYLE_CASES_DIR" not in os.environ and "TEXTSTYLE_AUDIT_LOG" not in os.environ
    text = caplog.text
    assert "TEXTSTYLE_CASES_DIR" in text and "TEXTSTYLE_AUDIT_LOG" in text
    assert secret not in text and "legacy-audit-value" not in text
