"""Build a dataset's audit, split, pair and dataset manifests from a YAML config.

    uv run python -m textstyle_eval.datasets <config.yaml> [--out data/derived]

Writes to <out>/<dataset_id>/seed-<seed>/. Prints counts only, never text.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

from textstyle_eval.datasets.asf_lists import AsfListsAdapter
from textstyle_eval.datasets.audit import AuditConfig
from textstyle_eval.datasets.base import BaseAdapter
from textstyle_eval.datasets.convokit_subreddit import AuthorExclusion, ConvoKitSubredditAdapter
from textstyle_eval.datasets.enron_email import EnronEmailAdapter
from textstyle_eval.datasets.million_authors import MillionAuthorsAdapter
from textstyle_eval.datasets.nus_sms import NusSmsAdapter
from textstyle_eval.datasets.rj_adversarial import RjAdversarialAdapter
from textstyle_eval.datasets.style_embedding_data import StyleEmbeddingDataAdapter
from textstyle_eval.datasets.synthetic_fixture import SyntheticFixtureAdapter
from textstyle_eval.datasets.ubuntu_irc import UbuntuIrcAdapter

# Real datasets stay locked until the user approves their dataset card.
GATED_DATASETS = frozenset(
    {
        "convokit_subreddit",
        "style_embedding_data",
        "enron_email",
        "nus_sms_corpus",
        "rj_adversarial",
        "million_authors_corpus",
        "ubuntu_irc",
        "asf_mailing_lists",
    }
)


def _utc(value: Any) -> datetime | None:
    """YAML date/datetime/ISO string -> aware UTC datetime (dates = midnight UTC)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=UTC)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def make_adapter(cfg: Mapping[str, Any], base_dir: Path) -> BaseAdapter:
    name = cfg["dataset"]
    audit_cfg = dict(cfg.get("audit", {}))
    if "exclude_if_eligible_under" in audit_cfg:
        audit_cfg["exclude_if_eligible_under"] = tuple(audit_cfg["exclude_if_eligible_under"])
    audit = AuditConfig(**audit_cfg)
    source = base_dir / cfg["source"]
    if name == "synthetic_fixture":
        return SyntheticFixtureAdapter(source, audit_config=audit)
    if name not in GATED_DATASETS:
        raise ValueError(f"unknown dataset {name!r}")
    decision = cfg.get("source_rights_decision_id")
    if not decision:
        raise PermissionError(
            f"{name} needs an approved dataset card (source_rights_decision_id) before use"
        )
    common: dict[str, Any] = {
        "audit_config": audit,
        "dataset_version": cfg.get("dataset_version"),
        "source_rights_decision_id": decision,
    }
    if name == "convokit_subreddit":
        rng = cfg.get("date_range") or {}
        ex = cfg.get("exclude_authors")
        return ConvoKitSubredditAdapter(
            source,
            cfg["subreddits"],
            date_from=_utc(rng.get("from")),
            date_to=_utc(rng.get("to")),
            thread_ids=cfg.get("thread_ids", "conversation_id"),
            exclude_authors=None
            if ex is None
            else AuthorExclusion(
                active_from=_utc(ex.get("active_from")),
                scan=tuple(ex.get("scan", ())),
                any_time_in=tuple(ex.get("any_time_in", ())),
            ),
            **common,
        )
    if name == "enron_email":
        return EnronEmailAdapter(source, quote_rules=str(cfg.get("quote_rules", "v1")), **common)
    if name == "nus_sms_corpus":
        return NusSmsAdapter(source, **common)
    if name == "rj_adversarial":
        tasks = cfg.get("tasks")
        return RjAdversarialAdapter(source, tasks=tasks, **common)
    if name == "asf_mailing_lists":
        return AsfListsAdapter(source, **common)
    if name == "ubuntu_irc":
        return UbuntuIrcAdapter(
            source,
            min_author_messages=int(cfg.get("min_author_messages", 200)),
            max_messages_per_author=int(cfg.get("max_messages_per_author", 200)),
            below_author_messages=None
            if cfg.get("below_author_messages") is None
            else int(cfg["below_author_messages"]),
            seed=int(cfg["seed"]),
            **common,
        )
    if name == "million_authors_corpus":
        return MillionAuthorsAdapter(source, shard_list=cfg.get("shard_list"), **common)
    files = sorted(source.glob("*.tsv")) if source.is_dir() else [source]
    return StyleEmbeddingDataAdapter(files, **common)


def build(config_path: Path, out_root: Path, base_dir: Path) -> dict[str, Path]:
    cfg = yaml.safe_load(config_path.read_text())
    adapter = make_adapter(cfg, base_dir)
    seed = int(cfg["seed"])
    adapter.build_corpora(cfg, seed)
    return adapter.write_manifests(out_root / adapter.dataset_id / f"seed-{seed}")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--out", type=Path, default=Path("data/derived"))
    parser.add_argument("--base-dir", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    paths = build(args.config, args.out, args.base_dir)
    manifest = json.loads(paths["dataset_manifest"].read_text())
    print(json.dumps(manifest, indent=1, sort_keys=True))
    for kind, path in paths.items():
        print(f"{kind}: {path}")
