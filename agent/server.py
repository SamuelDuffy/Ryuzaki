"""Local extraction server for the case-preparation agent (runs in the MLX environment).

    ~/.local/mlx-venv/bin/python -I agent/server.py [--port 8765] [--model 7b]

Binds to 127.0.0.1 only. POST /extract {"request": str, "files": {file name: [account names]}}
returns {"extraction": {...}} - the model's reading of the request (intent, scope, names as typed,
known / questioned with the file each side points to, files; schema in
textstyle_api.agent_tools.EXTRACT_SCHEMA). The model sees account names only, never message
text. It never resolves names, chooses actions or runs anything: the API
(textstyle_api.agent_tools.resolve + validate) does that deterministically, and the examiner
approves the plan. POST /describe {"facts": {...}} returns {"sentence": str}: one sentence about a
case file written from its facts only (format, counts, dates, kind of writing; no names, no
message text). The API (textstyle_api.agent_describe) checks the sentence deterministically and
falls back to a template when it fails. POST /review {"warnings": [{id, text, action}]} returns
{"review": {"order": [ids], "texts": {id: text}}}: the skeptical reviewer's deterministic
warnings (A7), reordered and reworded only; the API (textstyle_api.agent_review) rejects any
answer that adds a warning, a number or a likelihood claim.
POST /phrase-alternatives {"side": "known"|"questioned", "options": [{id, text}]} returns
{"phrasing": {"order": [ids], "texts": {id: text}}}: the short lines under the gate's
deterministic alternatives (A5), reordered and reworded only; the API
(textstyle_api.agent_alternatives) rejects any answer that adds or drops an alternative, a
number, an exhibit id or a file name, or uses likelihood or identity language.
POST /map {"structure": {...}} returns {"proposal": {...}}:
which fields of an unrecognised CSV/JSON file hold the account, the message text, the time and
the conversation, from the file's STRUCTURE only (field paths, kinds, fill rates, sample rows
with every value replaced by its shape; textstyle_api.field_mapping). The API checks the
proposal deterministically and falls back to fixed rules when it fails. Model:
Qwen2.5-7B-Instruct-4bit (Apache-2.0), chosen in X15 (87% on a held-out set, 0 unsafe
calls). No network calls, no paid API.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "agent_tools", ROOT / "apps" / "api" / "textstyle_api" / "agent_tools.py"
)
assert _spec is not None and _spec.loader is not None
tools = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tools)

MODELS = {
    "7b": ("mlx-community/Qwen2.5-7B-Instruct-4bit", "c26a38f6a37d0a51b4e9a1eb3026530fa35d9fed"),
    "1.5b": (
        "mlx-community/Qwen2.5-1.5B-Instruct-4bit",
        "8b403126fc14f14cfc99bb4cfa72ecbc129ea677",
    ),
}
MAX_REQUEST_CHARS = 2000
MAX_FACTS_CHARS = 4000
MAX_STRUCTURE_CHARS = 24_000
# Example reasons shown to the model; each must pass the API's reason check (tested).
MAP_EXAMPLE_REASONS = {
    "speaker": "Short repeated text: median 2 words, distinct rate 0.08, fill rate 1.0.",
    "text": "Longest varied text: median 14 words, distinct rate 1.0, fill rate 1.0.",
    "timestamp": "Holds ISO times, fill rate 1.0.",
}
# Words the API's checks reject (textstyle_api.agent_describe.BANNED); named in the prompts so
# the model avoids them. The checks themselves stay as they are.
AVOID_WORDS = (
    "author, writer, wrote, written, identity, likely, probably, possibly, suggests, "
    "indicates, matches, style, tone"
)
MAP_PROMPT = (
    "You map the fields of a message file for a forensic examiner. You get the file's "
    "STRUCTURE as JSON: field paths, each field's kind (text, timestamp, number, email, ...), "
    "fill_rate, distinct_rate (low = repeated values such as account names), median_words, and "
    "sample rows where every value is replaced by its kind and size. You never see the "
    "messages. Choose: 'speaker' (the account that sent each message: short, repeated values; "
    "it may be a text, email or number field), 'text' (the message itself: the longest varied "
    "text), and if present 'timestamp' (ISO times or epoch seconds) and 'conversation_id' "
    "(thread, channel or conversation). Always choose a 'speaker' and a 'text' field. Use only "
    "field paths from the structure, copied exactly, each at most once.\n"
    "Reply with ONE JSON object and nothing else: no explanation before or after it and no "
    "code fence. Use exactly these lowercase keys, with 'field' and 'reason' inside each role:\n"
    '{"speaker": {"field": "<path>", "reason": "' + MAP_EXAMPLE_REASONS["speaker"] + '"}, '
    '"text": {"field": "<path>", "reason": "' + MAP_EXAMPLE_REASONS["text"] + '"}, '
    '"timestamp": {"field": "<path>", "reason": "' + MAP_EXAMPLE_REASONS["timestamp"] + '"}, '
    '"conversation_id": null}\n'
    "Use null for a role the file does not have. Each reason is one line under 100 characters "
    "about the field's kind, length, distinct rate and fill rate only, like the examples. "
    "Write rates as decimals (fill rate 1.0), never with a percent sign or the word percent. "
    "Do not repeat field names in a reason. Never use these words in a reason: " + AVOID_WORDS + "."
)
DESCRIBE_PROMPT = (
    "You write ONE plain sentence describing a case file for a forensic examiner, using ONLY "
    "the facts given as JSON. Mention the format, the number of accounts, the number of "
    "messages, the date range when given, and the kind of writing. Keep it under 30 words and "
    "200 characters, on one line, ending with a single full stop.\n"
    "Numbers: write them as digits, exactly as they appear in the facts. Never compute new "
    "numbers (no totals, averages, durations or percentages) and do not list the per-account "
    "counts. Do not use number words such as one, single, both or pair: write 1 account.\n"
    "Dates: write them like 2021-03-05 or 5 March 2021, with month names in full and no "
    "abbreviations. When first_message_date is null, write that the dates are unknown and give "
    "no date, month or year. When kind_of_writing_checked is false, write that the kind of "
    "writing was guessed from the format.\n"
    "Say nothing about who wrote the messages, their style or tone, or how likely anything is. "
    "Call the people accounts. Never use these words: " + AVOID_WORDS + ", or any weekday.\n"
    "Output the sentence only: no quotes, no label, no markdown."
)
MAX_REVIEW_CHARS = 8000
REVIEW_PROMPT = (
    "You help a forensic examiner read warnings about a planned writing comparison. The "
    "warnings come from fixed checks and are given as JSON. Put them in the order the examiner "
    "should read them (most important first) and reword each one in plain, short English. Keep "
    "every fact, number and exhibit id (E1, E2, ...) exactly; add no new facts, numbers, "
    "warnings or advice. Never say how likely anything is, never say who wrote anything, and "
    "never say a warning can be ignored. Reply with ONE JSON object and nothing else: "
    '{"order": [warning ids], "texts": {warning id: reworded text}}.'
)
MAX_ALTERNATIVES_CHARS = 2000
ALTERNATIVES_PROMPT = (
    "You help a forensic examiner read a short list of accounts that fixed checks found usable "
    "on one side of a planned writing comparison. Each item is one line saying which exhibit "
    "(E1, E2, ...) and file the account is in and how many messages it has. Put the items in "
    "the order the examiner should read them and reword each line in plain, short English. "
    "Keep every exhibit id, file name and number exactly as given; add no new facts, numbers, "
    "files, accounts or advice. Never say how likely anything is, never say who wrote "
    "anything, and never say one item is better than another. Reply with ONE JSON object and "
    'nothing else: {"order": [item ids], "texts": {item id: reworded line}}.'
)


class Extractor:
    def __init__(self, key: str) -> None:
        from mlx_lm import generate, load  # type: ignore[import-not-found]

        repo, rev = MODELS[key]
        self.model, self.tok = load(repo, revision=rev)
        self._generate = generate
        self._lock = threading.Lock()  # one generation at a time on the GPU
        self.name = f"{repo}@{rev}"

    def _chat(self, system: str, user: str, max_tokens: int) -> str:
        msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        prompt = self.tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
        with self._lock:
            out: str = self._generate(self.model, self.tok, prompt=prompt, max_tokens=max_tokens)
        return out

    def describe(self, facts: dict[str, Any]) -> str:
        """One sentence from the file's facts. Unchecked here: the API validates it."""
        user = f"Facts: {json.dumps(facts, sort_keys=True)}"
        return self._chat(DESCRIBE_PROMPT, user, max_tokens=80).strip()

    def review(self, warnings: list[dict[str, Any]]) -> dict[str, Any]:
        """Order and rewording of the reviewer's warnings. Unchecked here: the API validates
        it and keeps the deterministic warnings when anything fails."""
        user = f"Warnings: {json.dumps(warnings, sort_keys=True)}"
        out = self._chat(REVIEW_PROMPT, user, max_tokens=600)
        try:
            return tools.parse(out)
        except (ValueError, json.JSONDecodeError):
            return {}

    def phrase_alternatives(self, side: str, options: list[dict[str, Any]]) -> dict[str, Any]:
        """Order and rewording of the alternatives' lines. Unchecked here: the API validates
        it and keeps the deterministic lines when anything fails."""
        user = f"Side: {side}\nItems: {json.dumps(options, sort_keys=True)}"
        out = self._chat(ALTERNATIVES_PROMPT, user, max_tokens=300)
        try:
            return tools.parse(out)
        except (ValueError, json.JSONDecodeError):
            return {}

    def map_fields(self, structure: dict[str, Any]) -> dict[str, Any]:
        """A proposed mapping from the structure only. Unchecked here: the API validates it."""
        user = f"Structure: {json.dumps(structure, sort_keys=True)}"
        out = self._chat(MAP_PROMPT, user, max_tokens=400)
        try:
            return tools.parse(out)
        except (ValueError, json.JSONDecodeError):
            return {}

    def __call__(self, request: str, files: dict[str, list[str]]) -> dict[str, Any]:
        user = tools.extract_user(request, files)
        out = self._chat(tools.EXTRACT_PROMPT, user, max_tokens=300)
        try:
            ext = tools.parse(out)
        except (ValueError, json.JSONDecodeError):
            ext = {"intent": "unclear"}
        return ext if ext.get("intent") in tools.INTENTS else {"intent": "unclear"}


def make_handler(extract: Extractor) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _describe(self) -> None:
            try:
                n = int(self.headers.get("Content-Length", "0"))
                facts = json.loads(self.rfile.read(min(n, 64_000)))["facts"]
                if not isinstance(facts, dict) or len(json.dumps(facts)) > MAX_FACTS_CHARS:
                    raise ValueError
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                self._send(400, {"error": "expected {facts: {...}} (<= 4000 chars)"})
                return
            self._send(200, {"sentence": extract.describe(facts), "model": extract.name})

        def _review(self) -> None:
            try:
                n = int(self.headers.get("Content-Length", "0"))
                warnings = json.loads(self.rfile.read(min(n, 64_000)))["warnings"]
                if (
                    not isinstance(warnings, list)
                    or not all(isinstance(w, dict) for w in warnings)
                    or len(json.dumps(warnings)) > MAX_REVIEW_CHARS
                ):
                    raise ValueError
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                self._send(400, {"error": "expected {warnings: [{...}]} (<= 8000 chars)"})
                return
            self._send(200, {"review": extract.review(warnings), "model": extract.name})

        def _alternatives(self) -> None:
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(n, 64_000)))
                side, options = body["side"], body["options"]
                if (
                    side not in ("known", "questioned")
                    or not isinstance(options, list)
                    or not all(isinstance(o, dict) for o in options)
                    or len(json.dumps(options)) > MAX_ALTERNATIVES_CHARS
                ):
                    raise ValueError
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                self._send(400, {"error": "expected {side, options: [{...}]} (<= 2000 chars)"})
                return
            self._send(
                200,
                {"phrasing": extract.phrase_alternatives(side, options), "model": extract.name},
            )

        def _map(self) -> None:
            try:
                n = int(self.headers.get("Content-Length", "0"))
                structure = json.loads(self.rfile.read(min(n, 64_000)))["structure"]
                if (
                    not isinstance(structure, dict)
                    or len(json.dumps(structure)) > MAX_STRUCTURE_CHARS
                ):
                    raise ValueError
            except (ValueError, KeyError, TypeError, json.JSONDecodeError):
                self._send(400, {"error": "expected {structure: {...}} (<= 24000 chars)"})
                return
            self._send(200, {"proposal": extract.map_fields(structure), "model": extract.name})

        def do_POST(self) -> None:
            if self.path == "/describe":
                self._describe()
                return
            if self.path == "/review":
                self._review()
                return
            if self.path == "/phrase-alternatives":
                self._alternatives()
                return
            if self.path == "/map":
                self._map()
                return
            if self.path != "/extract":
                self._send(404, {"error": "not found"})
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(min(n, 64_000)))
                req, files = body["request"], body.get("files", {})
                if isinstance(files, list):  # older clients: file names only
                    files = {str(f): [] for f in files}
                if (
                    not isinstance(req, str)
                    or not isinstance(files, dict)
                    or not all(isinstance(v, list) for v in files.values())
                    or len(req) > MAX_REQUEST_CHARS
                ):
                    raise ValueError
            except (ValueError, KeyError, AttributeError, json.JSONDecodeError):
                self._send(
                    400,
                    {"error": "expected {request: str (<= 2000 chars), files: {file: [accounts]}}"},
                )
                return
            structure = {str(f): [str(a) for a in accs] for f, accs in files.items()}
            self._send(200, {"extraction": extract(req, structure), "model": extract.name})

        def log_message(self, format: str, *args: Any) -> None:
            return  # never log request text

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--model", choices=sorted(MODELS), default="7b")
    a = ap.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", a.port), make_handler(Extractor(a.model)))
    routes = "/extract, /describe, /review, /phrase-alternatives and /map"
    print(f"agent server on http://127.0.0.1:{a.port}: {routes}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
