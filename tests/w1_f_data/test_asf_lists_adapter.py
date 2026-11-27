from __future__ import annotations

from pathlib import Path

from textstyle_eval.datasets.asf_lists import AsfListsAdapter, is_automated, mostly_code


def _mbox(path: Path, msgs: list[tuple[str, str, str]]) -> None:
    parts = []
    for i, (sender, subject, body) in enumerate(msgs):
        parts.append(
            f"From {sender} Mon Jan  1 00:00:00 2018\n"
            f"From: Someone <{sender}>\nSubject: {subject}\n"
            f"Message-ID: <m{i}@{path.parent.name}>\n"
            f"Date: Mon, 01 Jan 2018 10:{i % 60:02d}:00 +0000\n"
            f"Content-Type: text/plain; charset=utf-8\n\n{body}\n"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(parts))


def test_filters_bots_code_and_quotes(tmp_path: Path) -> None:
    _mbox(
        tmp_path / "user@spark.apache.org" / "2018-01.mbox",
        [
            (
                "alice@example.org",
                "q1",
                "I tried the setting you suggested and it works now.\n\n> old quoted text",
            ),
            ("jira@apache.org", "issue", "Created SPARK-1 synthetic issue"),
            (
                "bob@example.org",
                "log",
                "at org.x.Foo(Foo.java:12)\nat org.x.Bar(Bar.java:9)\n{ a = 1; }",
            ),
            ("bob@example.org", "q2", "Thanks, that explanation makes sense to me."),
        ],
    )
    msgs = list(AsfListsAdapter(tmp_path, cache_dir=tmp_path / "cache")._read_raw())
    again = list(AsfListsAdapter(tmp_path, cache_dir=tmp_path / "cache")._read_raw())
    assert [m.model_dump() for m in again] == [m.model_dump() for m in msgs]  # cache hit
    assert list((tmp_path / "cache").glob("*.jsonl.gz"))
    assert {m.author_id for m in msgs} == {"alice@example.org", "bob@example.org"}
    assert all(m.topic == "spark" and m.platform == "email" for m in msgs)
    assert all(">" not in m.text and "old quoted" not in m.text for m in msgs)
    assert len(msgs) == 2  # bot and stack-trace message dropped
    assert len({m.message_id for m in msgs}) == 2


def test_helpers() -> None:
    assert is_automated("jira@apache.org") and is_automated("notifications@github.com")
    assert is_automated("noreply@example.org") and not is_automated("alice@example.org")
    assert mostly_code("x = 1;\ny = 2;\n{z}") and not mostly_code(
        "A plain sentence here.\nAnother."
    )


def test_repeated_message_id_kept_once(tmp_path: Path) -> None:
    # the same Message-ID (<m0@...>) appears in two months' archives
    for month in ("2018-01", "2018-02"):
        _mbox(
            tmp_path / "dev@spark.apache.org" / f"{month}.mbox",
            [("alice@example.org", "q", "A synthetic reply about the build settings.")],
        )
    a = AsfListsAdapter(tmp_path, cache_dir=None)
    msgs = list(a._read_raw())
    assert len(msgs) == 1
    assert any("repeated_message_id" in w for w in a._read_warnings)
