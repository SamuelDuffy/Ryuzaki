"""AI-RT: registry, pinned offline install, loopback runtime adapter and the typed chat client.

Every runtime here is the deterministic fake (`FakeRuntime`); no test touches a real model or
the network. Weights are a few synthetic bytes.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from ryuzaki_api.model_runtime import (
    InputOverBudget,
    MalformedResponse,
    PinMismatch,
    RuntimeUnavailable,
)
from ryuzaki_api.model_runtime.fake_server import FakeReply, FakeRuntime
from ryuzaki_api.model_runtime.install import IntegrityError, fetch, import_bundle, verify
from ryuzaki_api.model_runtime.registry import (
    BUNDLED_REGISTRY,
    STAMP,
    install_state,
    load_registry,
    model_dir,
    weights_path,
)
from ryuzaki_api.model_runtime.runtime import (
    LoopbackChatClient,
    RequestLog,
    check_endpoint,
    detect,
)
from ryuzaki_api.model_runtime.service import local_chat_client, pinned_entry
from ryuzaki_api.settings import Settings
from ryuzaki_core.schemas.local_model import (
    ChatBudget,
    ChatMessage,
    ModelRegistry,
    ModelRegistryEntry,
    ToolSpec,
)

WEIGHTS = b"GGUF synthetic weights for tests"
CONFIG = b'{"synthetic": true}'
REV = "1" * 40
CANARY = "CANARY-7f3a-not-for-logs"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make_entry(rev: str = REV, served: str = "synthetic-q4") -> ModelRegistryEntry:
    return ModelRegistryEntry(
        model_id="synthetic-org/Synthetic-GGUF",
        revision=rev,
        files=(
            {"path": "model.gguf", "sha256": _sha(WEIGHTS), "size_bytes": len(WEIGHTS)},
            {"path": "sub/config.json", "sha256": _sha(CONFIG), "size_bytes": len(CONFIG)},
        ),
        weights_file="model.gguf",
        licence="synthetic",
        purpose="tests",
        context_tokens=4096,
        served_name=served,
    )


def _bytes_for(path: str) -> bytes:
    return WEIGHTS if path == "model.gguf" else CONFIG


def good_downloader(_repo: str, _rev: str, filename: str, dest: Path) -> Path:
    p = dest / filename
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(_bytes_for(filename))
    return p


@pytest.fixture
def entry() -> ModelRegistryEntry:
    return make_entry()


@pytest.fixture
def installed(tmp_path: Path, entry: ModelRegistryEntry) -> Path:
    models = tmp_path / "models"
    fetch(entry, models, good_downloader)
    return models


# -- registry -------------------------------------------------------------------------------------


def test_bundled_registry_is_pinned_and_unevaluated() -> None:
    reg = load_registry(BUNDLED_REGISTRY)
    assert reg.models, "the bundled registry lists the plan's first configuration"
    for m in reg.models:
        assert len(m.revision) == 40
        assert m.evaluation_status == "unevaluated"
        assert m.evaluation_run_id is None
        # GGUF for the chat runtimes; LE10's whisper.cpp speech model is a GGML `.bin`.
        assert m.weights.path.endswith((".gguf", ".bin"))


# -- install --------------------------------------------------------------------------------------


def test_fetch_verifies_then_stamps(installed: Path, entry: ModelRegistryEntry) -> None:
    root = model_dir(installed, entry)
    assert root == installed / "synthetic-org--Synthetic-GGUF" / REV
    assert (root / "sub/config.json").read_bytes() == CONFIG
    assert json.loads((root / STAMP).read_text())["revision"] == REV
    assert install_state(installed, entry).state == "installed"
    verify(entry, installed)
    assert not any((installed / ".staging").iterdir())


def test_fetch_refuses_a_tampered_download(tmp_path: Path, entry: ModelRegistryEntry) -> None:
    def bad(_r: str, _v: str, filename: str, dest: Path) -> Path:
        p = dest / filename
        p.parent.mkdir(parents=True, exist_ok=True)
        data = _bytes_for(filename)
        p.write_bytes(data[:-1] + b"X" if filename == "model.gguf" else data)
        return p

    with pytest.raises(IntegrityError, match="SHA-256 mismatch"):
        fetch(entry, tmp_path / "models", bad)
    assert install_state(tmp_path / "models", entry).state == "missing"


def test_install_state_and_verify_catch_changes(installed: Path, entry: ModelRegistryEntry) -> None:
    w = weights_path(installed, entry)
    w.write_bytes(WEIGHTS[:-1] + b"Y")  # same size, different bytes
    assert install_state(installed, entry).state == "installed"  # the stamp check is cheap
    with pytest.raises(IntegrityError):
        verify(entry, installed)  # the full re-hash catches it
    w.write_bytes(b"short")
    assert install_state(installed, entry).state == "incomplete"
    w.write_bytes(WEIGHTS)
    (model_dir(installed, entry) / STAMP).unlink()
    assert install_state(installed, entry).state == "unverified"


def _bundle(root: Path, entry: ModelRegistryEntry, tamper: bool = False) -> Path:
    d = root / entry.model_id.replace("/", "--") / entry.revision
    for f in entry.files:
        p = d / f.path
        p.parent.mkdir(parents=True, exist_ok=True)
        data = _bytes_for(f.path)
        p.write_bytes(b"Z" * len(data) if tamper and f.path == "model.gguf" else data)
    return root


def test_import_bundle_hashes_before_use(tmp_path: Path, entry: ModelRegistryEntry) -> None:
    bundle = _bundle(tmp_path / "bundle", entry)
    (bundle / "unknown--Model" / ("2" * 40)).mkdir(parents=True)
    reg = ModelRegistry(models=(entry,))
    res = import_bundle(bundle, reg, tmp_path / "models")
    assert [m.revision for m in res.installed] == [REV]
    assert res.ignored == [f"unknown--Model/{'2' * 40}"]
    assert install_state(tmp_path / "models", entry).state == "installed"


def test_import_bundle_rejects_a_bad_file(tmp_path: Path, entry: ModelRegistryEntry) -> None:
    bundle = _bundle(tmp_path / "bundle", entry, tamper=True)
    with pytest.raises(IntegrityError):
        import_bundle(bundle, ModelRegistry(models=(entry,)), tmp_path / "models")
    assert install_state(tmp_path / "models", entry).state == "missing"


# -- endpoint boundary and detection --------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:8080",
        "https://api.example.com",
        "http://user:pw@127.0.0.1:8080",
        "http://127.0.0.1:8080/v1",
        "ftp://127.0.0.1",
        "http://127.0.0.1.example.com",
    ],
)
def test_only_bare_loopback_endpoints(url: str) -> None:
    with pytest.raises(ValueError):
        check_endpoint(url)


def test_loopback_endpoints_accepted() -> None:
    assert check_endpoint("http://127.0.0.1:8080/") == "http://127.0.0.1:8080"
    assert check_endpoint("http://localhost:11434") == "http://localhost:11434"
    assert check_endpoint("http://[::1]:8080") == "http://[::1]:8080"


def test_detect_both_runtimes_and_unreachable() -> None:
    with FakeRuntime(kind="llama_cpp", served_name="x", version="b9999") as fake:
        info = detect(fake.url)
        assert (info.kind, info.version, info.healthy) == ("llama_cpp", "b9999", True)
        url = fake.url
    with FakeRuntime(kind="ollama", served_name="x", version="0.99.0") as fake:
        assert detect(fake.url).kind == "ollama"
    with pytest.raises(RuntimeUnavailable):
        detect(url)  # stopped


# -- chat -----------------------------------------------------------------------------------------

MSGS = [
    ChatMessage(role="system", content="synthetic system"),
    ChatMessage(role="user", content=f"synthetic question {CANARY}"),
]
TOOLS = [ToolSpec(name="search", description="scoped search", parameters={"type": "object"})]


def _llama(models: Path, entry: ModelRegistryEntry, **kw: object) -> FakeRuntime:
    return FakeRuntime(
        kind="llama_cpp",
        served_name=entry.served_name,
        model_path=str(weights_path(models, entry)),
        **kw,  # type: ignore[arg-type]
    )


def test_chat_round_trip_records_what_answered(
    installed: Path, entry: ModelRegistryEntry, tmp_path: Path
) -> None:
    call = {"id": "c1", "type": "function", "function": {"name": "search", "arguments": '{"q":1}'}}
    bad = {"id": "c2", "type": "function", "function": {"name": "search", "arguments": "[1"}}
    log = RequestLog(tmp_path / "case" / "model_runtime" / "requests.jsonl")
    script = [
        FakeReply(content=f"echo {CANARY}", tool_calls=[call, bad], finish_reason="tool_calls")
    ]
    with _llama(installed, entry, script=script, version="b1234") as fake:
        client = LoopbackChatClient(fake.url, entry, installed, "agency_server", log)
        resp = client.chat(MSGS, TOOLS, ChatBudget())
        [req] = fake.requests
    assert resp.answered_by.model_id == entry.model_id
    assert resp.answered_by.revision == REV
    assert resp.answered_by.runtime == "llama_cpp"
    assert resp.answered_by.runtime_version == "b1234"
    assert resp.answered_by.reported_model == entry.served_name
    assert resp.answered_by.weights_sha256 == _sha(WEIGHTS)
    assert resp.finish_reason == "tool_calls"
    assert [(c.call_id, c.arguments) for c in resp.tool_calls] == [("c1", {"q": 1})]
    assert resp.malformed_tool_calls == 1
    assert resp.usage.prompt_tokens == 20
    # The request carries the pin, deterministic decoding and no cross-case prompt cache.
    assert req["body"]["model"] == entry.served_name
    assert req["body"]["temperature"] == 0
    assert req["body"]["cache_prompt"] is False
    assert req["body"]["tools"][0]["function"]["name"] == "search"
    assert req["headers"]["X-Ryuzaki-Model-Revision"] == REV
    # The per-case log has metadata only.
    text = log.path.read_text()
    assert CANARY not in text
    rec = json.loads(text)
    assert rec["outcome"] == "ok"
    assert rec["revision"] == REV
    assert rec["n_tool_calls"] == 1


def test_workstation_may_reuse_prompt_cache(installed: Path, entry: ModelRegistryEntry) -> None:
    with _llama(installed, entry) as fake:
        LoopbackChatClient(fake.url, entry, installed).chat(MSGS, [], ChatBudget())
        assert fake.requests[0]["body"]["cache_prompt"] is True
        assert "tools" not in fake.requests[0]["body"]


def test_refused_when_another_model_answers(installed: Path, entry: ModelRegistryEntry) -> None:
    with _llama(installed, entry, answer_as="other-model") as fake, pytest.raises(PinMismatch):
        LoopbackChatClient(fake.url, entry, installed).chat(MSGS, [], ChatBudget())


def test_refused_when_llama_loaded_other_weights(
    installed: Path, entry: ModelRegistryEntry, tmp_path: Path
) -> None:
    other = make_entry(rev="3" * 40, served="synthetic-q4b")
    with _llama(installed, entry) as fake:
        fake.model_path = str(tmp_path / "elsewhere.gguf")
        with pytest.raises(PinMismatch):
            LoopbackChatClient(fake.url, entry, installed).chat(MSGS, [], ChatBudget())
        fake.model_path = str(weights_path(installed, entry))
        # A different revision of the same model is a different pin (and is not installed).
        with pytest.raises(PinMismatch):
            LoopbackChatClient(fake.url, other, installed).chat(MSGS, [], ChatBudget())
        assert fake.requests == []  # nothing was sent before the pin was refused


def test_refused_when_weights_not_hash_verified(installed: Path, entry: ModelRegistryEntry) -> None:
    (model_dir(installed, entry) / STAMP).unlink()
    with _llama(installed, entry) as fake, pytest.raises(PinMismatch, match="not hash-verified"):
        LoopbackChatClient(fake.url, entry, installed).chat(MSGS, [], ChatBudget())


def test_ollama_pin_is_the_weights_blob(entry: ModelRegistryEntry, tmp_path: Path) -> None:
    sha = _sha(WEIGHTS)
    with FakeRuntime(kind="ollama", served_name=entry.served_name, weights_sha256=sha) as f:
        resp = LoopbackChatClient(f.url, entry, tmp_path).chat(MSGS, [], ChatBudget())
        assert resp.answered_by.runtime == "ollama"
        assert "cache_prompt" not in f.requests[0]["body"]
        f.weights_sha256 = "f" * 64
        with pytest.raises(PinMismatch):
            LoopbackChatClient(f.url, entry, tmp_path).chat(MSGS, [], ChatBudget())
    with (
        FakeRuntime(kind="ollama", served_name="not-it", weights_sha256=sha) as f,
        pytest.raises(PinMismatch),
    ):
        LoopbackChatClient(f.url, entry, tmp_path).chat(MSGS, [], ChatBudget())


def test_input_over_budget_is_not_sent(
    installed: Path, entry: ModelRegistryEntry, tmp_path: Path
) -> None:
    log = RequestLog(tmp_path / "r.jsonl")
    with _llama(installed, entry) as fake:
        with pytest.raises(InputOverBudget):
            LoopbackChatClient(fake.url, entry, installed, log=log).chat(
                MSGS, [], ChatBudget(max_input_chars=10)
            )
        assert fake.requests == []
    assert json.loads(log.path.read_text())["outcome"] == "input_over_budget"


def test_unready_and_malformed(installed: Path, entry: ModelRegistryEntry) -> None:
    with _llama(installed, entry, healthy=False) as fake, pytest.raises(RuntimeUnavailable):
        LoopbackChatClient(fake.url, entry, installed).chat(MSGS, [], ChatBudget())
    with _llama(installed, entry) as fake:
        orig = fake.post

        def broken(path: str, body: dict[str, object], headers: dict[str, str]):  # type: ignore[no-untyped-def]
            status, payload = orig(path, body, headers)
            return (
                (status, {"model": payload["model"]})
                if path.endswith("completions")
                else (
                    status,
                    payload,
                )
            )

        fake.post = broken  # type: ignore[method-assign]
        with pytest.raises(MalformedResponse):
            LoopbackChatClient(fake.url, entry, installed).chat(MSGS, [], ChatBudget())


# -- service wiring -------------------------------------------------------------------------------


def _registry_file(tmp_path: Path, entry: ModelRegistryEntry) -> Path:
    p = tmp_path / "registry.json"
    p.write_text(ModelRegistry(models=(entry,)).model_dump_json())
    return p


def test_factory_refuses_unconfigured_and_unregistered(
    tmp_path: Path, entry: ModelRegistryEntry
) -> None:
    reg = _registry_file(tmp_path, entry)
    with pytest.raises(RuntimeUnavailable):
        pinned_entry(Settings(investigation_model_endpoint=None, model_registry_path=reg))
    s = Settings(
        investigation_model_endpoint="http://127.0.0.1:9",
        investigation_model_revision="4" * 40,
        model_registry_path=reg,
    )
    with pytest.raises(PinMismatch):
        pinned_entry(s)
    s = Settings(
        investigation_model_endpoint="http://203.0.113.9:80",
        investigation_model_revision=REV,
        model_registry_path=reg,
    )
    with pytest.raises(RuntimeUnavailable):
        local_chat_client(s, "C1")


def test_factory_logs_inside_the_case(
    installed: Path, entry: ModelRegistryEntry, tmp_path: Path
) -> None:
    with _llama(installed, entry) as fake:
        s = Settings(
            cases_dir=tmp_path / "cases",
            investigation_model_endpoint=fake.url,
            investigation_model_revision=REV,
            model_registry_path=_registry_file(tmp_path, entry),
            models_dir=installed,
        )
        local_chat_client(s, "C7").chat(MSGS, [], ChatBudget())
        with pytest.raises(ValueError):
            local_chat_client(s, "../C7")
    log = tmp_path / "cases" / "C7" / "model_runtime" / "requests.jsonl"
    assert json.loads(log.read_text())["outcome"] == "ok"
