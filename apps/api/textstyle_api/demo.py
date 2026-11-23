"""Demo examples built in-process from the W1-A synthetic generator (fictional personas).

Each example is a pair of chat files the client can submit to /v1/comparisons.
Stamped DEMO_FIXTURE; no real messages are involved.
"""

from __future__ import annotations

from functools import cache

from textstyle_core.fixtures import generate_messages, make_personas
from textstyle_core.fixtures.generator import chat_txt

from .scoring import MOCK_PROFILE
from .transport import DemoExample, DemoFile

_TOPICS_A = ("cooking", "gaming", "hiking", "movies")
_TOPICS_B = ("music", "pets", "weather", "work")


def _example(
    example_id: str,
    title: str,
    description: str,
    file_a: DemoFile,
    speaker_a: str,
    file_b: DemoFile,
    speaker_b: str,
) -> DemoExample:
    return DemoExample(
        example_id=example_id,
        title=title,
        description=description,
        run_category="DEMO_FIXTURE",
        file_a=file_a,
        speaker_a=speaker_a,
        file_b=file_b,
        speaker_b=speaker_b,
        model_profile=MOCK_PROFILE,
    )


@cache
def demo_examples() -> tuple[DemoExample, ...]:
    personas = make_personas(40, seed=0)
    names = {p.persona_id: p.display_name for p in personas}
    group0 = generate_messages(personas[:4], seed=0)

    def lines(topics: tuple[str, ...]) -> list[tuple[str, str, str]]:
        out = []
        for m in group0:
            if m.topic in topics and m.timestamp_utc is not None:
                ts = m.timestamp_utc.strftime("%Y-%m-%d %H:%M:%S")
                out.append((ts, names[m.author_id], m.text))
        return out

    a = DemoFile(filename="demo_a.txt", media_type="text/plain", content=chat_txt(lines(_TOPICS_A)))
    b = DemoFile(filename="demo_b.txt", media_type="text/plain", content=chat_txt(lines(_TOPICS_B)))
    short = DemoFile(
        filename="demo_b_short.txt",
        media_type="text/plain",
        content=chat_txt(lines(_TOPICS_B)[:6]),
    )
    # p01 and p02 write enough text per side to pass the core quality gate; p00 does not.
    p0, p1 = names["p01"], names["p02"]
    short_speaker = lines(_TOPICS_B)[0][1]
    return (
        _example(
            example_id="same-persona-cross-topic",
            title="Same synthetic persona, different topics",
            description="Persona p01 in chats about four topics vs four other topics.",
            file_a=a,
            speaker_a=p0,
            file_b=b,
            speaker_b=p0,
        ),
        _example(
            example_id="different-persona-cross-topic",
            title="Different synthetic personas, different topics",
            description="Persona p01 vs persona p02, each on a different set of topics.",
            file_a=a,
            speaker_a=p0,
            file_b=b,
            speaker_b=p1,
        ),
        _example(
            example_id="insufficient-input",
            title="Too little text on one side",
            description="Side B has only a few messages, so the result is INCONCLUSIVE.",
            file_a=a,
            speaker_a=p0,
            file_b=short,
            speaker_b=short_speaker,
        ),
    )
