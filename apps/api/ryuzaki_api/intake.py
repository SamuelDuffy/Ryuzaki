"""Durable intake queue (RP02): a bounded batch of files, each received, checked and committed
as an exhibit, surviving a restart at any point.

Layout, inside the case directory (so it is deleted and expired with the case):

    <case>/intake/<batch_id>/batch.json       rewritten atomically after every transition
    <case>/intake/<batch_id>/<item_id>.part   receiving
    <case>/intake/<batch_id>/<item_id>.bin    stored, digest-verified, read-only (0400)

Item states:

    pending_upload -> receiving -> stored -> probing -> needs_mapping | needs_declaration |
                                                        needs_label | ready
    ready -> committing -> committed(E#)
    any pre-commit -> failed(code) | duplicate(of) | cancelled

A file of no supported type is not a failure: it is `ready` with reader `unsupported` and
commits as an exhibit, so no file is silently dropped. Commit is two-phase and idempotent:
the intent (`committing`, with its label) is written first, then the bytes go to
`files/E#.bin` through `_write_new` (O_EXCL: an original is never overwritten), then case.json,
then the audit event, then `committed`. `IntakeRunner.recover()` runs at app start and on first
access to a case, and finishes or rolls back whatever a killed process left.

The audit trail gets ids, hashes, sizes, types and fixed codes only: never a file name or any
content (the name the browser gave a file is kept in batch.json, like `filename` in case.json).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import logging
import os
import re
import secrets
import shutil
import threading
from datetime import datetime
from pathlib import Path, PurePath
from typing import Annotated, Any

from fastapi import Depends, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import Response
from ryuzaki_core.ingest import artifact_readers
from ryuzaki_core.ingest.artifact_readers import ArtifactReadError
from ryuzaki_core.ingest.image_formats import sniff as sniff_image
from ryuzaki_core.ingest.mp4_timing import is_mp4_video as _is_mp4_video
from ryuzaki_core.ingest.wav_audio import is_wav as _is_wav
from starlette.datastructures import Headers
from starlette.requests import ClientDisconnect

from .audit import sha256_hex
from .cases import (
    CaseIdPath,
    CaseStore,
    Store,
    _audit_failed,
    _get,
    _write_atomic,
    _write_new,
    artifact_entries,
    cases_router,
    exhibit_ids,
)
from .errors import ApiError, error_responses, not_found
from .log_redaction import SafeStr
from .routes import _SUFFIXES, Services, parse_preview
from .settings import Settings
from .transport_intake import (
    INTAKE_BATCH_ID_PATTERN,
    INTAKE_ITEM_ID_PATTERN,
    IntakeBatchCreate,
    IntakeBatchListResponse,
    IntakeBatchOut,
    IntakeItemOut,
    IntakeRetryRequest,
)

log = logging.getLogger("ryuzaki_api.intake")

BATCH_VERSION = "intake-v1"
_BATCH_ID = re.compile(INTAKE_BATCH_ID_PATTERN)
_ITEM_ID = re.compile(INTAKE_ITEM_ID_PATTERN)
_MAX_LABEL = 9999
# States before commit: cancel reaches them, and an abandoned batch cancels them.
_PRE_COMMIT = frozenset(
    {
        "pending_upload",
        "receiving",
        "stored",
        "probing",
        "needs_mapping",
        "needs_declaration",
        "needs_label",
        "ready",
        "failed",
        "duplicate",
    }
)
_RETRYABLE = frozenset({"failed", "needs_mapping", "needs_declaration", "needs_label", "duplicate"})
_WAITING = frozenset({"pending_upload", "receiving", "needs_mapping", "needs_declaration"})
_WORKING = frozenset({"stored", "probing", "ready", "committing"})
_TERMINAL_BATCH = frozenset({"cancelled", "abandoned"})
_OPEN_BATCH = frozenset({"open", "processing"})
# What a file name's extension says the bytes are (the magic bytes win when they disagree).
_EXT_TYPE = {
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".webp": "webp",
    ".tif": "tiff",
    ".tiff": "tiff",
    ".heic": "heic",
    ".heif": "heic",
    ".pdf": "pdf",
    **{s: "text" for s in _SUFFIXES},
}
_RASTER_TYPES = frozenset({"jpeg", "webp", "tiff", "heic"})
# Text formats whose bytes must be UTF-8 (email may carry other declared charsets).
_UTF8_SUFFIXES = frozenset({".txt", ".json", ".csv", ".jsonl", ".ndjson"})


def detect_type(head: bytes) -> str:
    """The type from the magic bytes only: png, jpeg, webp, tiff, heic (FF02), pdf, text (no NUL
    byte) or binary."""
    if head.startswith(artifact_readers.PNG_SIGNATURE):
        return "png"
    image = sniff_image(head)
    if image is not None:
        return image
    if head.startswith(b"%PDF-"):
        return "pdf"
    return "binary" if b"\x00" in head else "text"


def _suffix(name: str) -> str:
    return PurePath(name.lower()).suffix


def _type_mismatch(name: str, detected: str) -> bool:
    expected = _EXT_TYPE.get(_suffix(name))
    return expected is not None and expected != detected


def intake_body_limits(settings: Settings) -> tuple[tuple[str, re.Pattern[str], int], ...]:
    """The upload route's own body limit (one file, up to `max_artifact_bytes`)."""
    pattern = re.compile(
        r"/v1/cases/[0-9a-f]{32}/intake/batches/[0-9a-f]{16}/items/I[0-9]+/content"
    )
    return (("PUT", pattern, settings.max_artifact_bytes),)


def _now_iso(store: CaseStore) -> str:
    return store.now().isoformat()


def _next_label(taken: set[str]) -> str | None:
    n = max((int(t[1:]) for t in taken), default=0) + 1
    return f"E{n}" if n <= _MAX_LABEL else None


def _exhibit_shas(case: dict[str, Any]) -> dict[str, str]:
    """SHA-256 -> exhibit label, for every exhibit (message files and artifacts)."""
    out: dict[str, str] = {}
    for f in case["files"]:
        sha = f.get("preview", {}).get("sha256")
        if sha:
            out.setdefault(sha, f["file_id"])
    for a in artifact_entries(case):
        out.setdefault(a["sha256"], a["file_id"])
    return out


def _derive_state(batch: dict[str, Any]) -> str:
    if batch["state"] in _TERMINAL_BATCH:
        return str(batch["state"])
    states = {i["state"] for i in batch["items"]}
    if states & _WORKING:
        return "processing"
    if states & (_WAITING | {"needs_label"}):
        return "open"
    if states & {"failed", "duplicate"}:
        return "complete_with_errors"
    return "complete"


class IntakeRunner:
    """Moves intake items through their states. One per app; one background worker thread
    (started on first use, when `Settings.intake_worker`) runs `step()` until there is no work.
    Every batch.json change happens under the case store's lock."""

    def __init__(self, store: CaseStore, svc: Services) -> None:
        self._store = store
        self._svc = svc
        self._settings = svc.settings
        self._lock = store._lock
        self._receiving: set[tuple[str, str, str]] = set()
        self._probing: set[tuple[str, str, str]] = set()
        self._recovered: set[str] = set()
        self._work: set[tuple[str, str]] = set()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    # -- paths and persistence ------------------------------------------------------------

    def _intake_dir(self, case_id: str) -> Path:
        return self._store._case_dir(case_id) / "intake"

    def _batch_dir(self, case_id: str, batch_id: str) -> Path:
        if not _BATCH_ID.fullmatch(batch_id):
            raise ValueError("invalid batch id")
        return self._intake_dir(case_id) / batch_id

    def _staged(self, case_id: str, batch_id: str, item_id: str, ext: str) -> Path:
        if not _ITEM_ID.fullmatch(item_id):
            raise ValueError("invalid item id")
        return self._batch_dir(case_id, batch_id) / f"{item_id}.{ext}"

    def _load(self, case_id: str, batch_id: str) -> dict[str, Any] | None:
        try:
            path = self._batch_dir(case_id, batch_id) / "batch.json"
            batch: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None
        except OSError:
            log.warning("intake batch unreadable case=%s", SafeStr(case_id))
            return None
        return batch

    def _save(self, batch: dict[str, Any], touch: bool = True) -> None:
        if touch:
            batch["updated_at"] = _now_iso(self._store)
        batch["state"] = _derive_state(batch)
        d = self._batch_dir(batch["case_id"], batch["batch_id"])
        _write_atomic(d / "batch.json", json.dumps(batch, ensure_ascii=False).encode())

    def _batch_ids(self, case_id: str) -> list[str]:
        d = self._intake_dir(case_id)
        if not d.is_dir():
            return []
        return sorted(p.name for p in d.iterdir() if p.is_dir() and _BATCH_ID.fullmatch(p.name))

    def batches(self, case_id: str) -> list[dict[str, Any]]:
        with self._lock:
            found = [self._load(case_id, b) for b in self._batch_ids(case_id)]
        return sorted((b for b in found if b), key=lambda b: str(b["created_at"]))

    def batch(self, case_id: str, batch_id: str) -> dict[str, Any]:
        with self._lock:
            b = self._load(case_id, batch_id)
        if b is None:
            raise not_found()
        return b

    @staticmethod
    def _item(batch: dict[str, Any], item_id: str) -> dict[str, Any]:
        for it in batch["items"]:
            if it["item_id"] == item_id:
                found: dict[str, Any] = it
                return found
        raise not_found()

    def _drop_staged(self, case_id: str, batch_id: str, item_id: str) -> None:
        for ext in ("part", "bin"):
            p = self._staged(case_id, batch_id, item_id, ext)
            with contextlib.suppress(FileNotFoundError):
                p.chmod(0o600)
            p.unlink(missing_ok=True)

    def _audit(self, event: str, batch: dict[str, Any], **fields: Any) -> None:
        self._store._audit.append(
            event, case_id=batch["case_id"], intake_batch_id=batch["batch_id"], **fields
        )

    def _audit_safe(self, event: str, batch: dict[str, Any], **fields: Any) -> None:
        self._store._audit_safe(
            event, case_id=batch["case_id"], intake_batch_id=batch["batch_id"], **fields
        )

    def _fail(self, batch: dict[str, Any], item: dict[str, Any], code: str) -> None:
        item["state"] = "failed"
        item["failure_code"] = code
        self._audit_safe(
            "intake_item_failed", batch, intake_item_id=item["item_id"], failure_code=code
        )
        log.info("intake item failed item=%s code=%s", SafeStr(item["item_id"]), SafeStr(code))

    # -- the worker -----------------------------------------------------------------------

    def kick(self, case_id: str, batch_id: str) -> None:
        self._work.add((case_id, batch_id))
        if not self._settings.intake_worker:
            return
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="intake", daemon=True)
            self._thread.start()
        self._wake.set()

    def _run(self) -> None:
        while True:
            self._wake.wait()
            self._wake.clear()
            try:
                while self.step():
                    pass
            except Exception as e:  # keep the worker alive; ids and the type only
                log.error("intake step failed type=%s", SafeStr(type(e).__name__))

    def step(self) -> bool:
        """Advance one item (probe one stored item, else commit one ready item). False when
        there is nothing to do."""
        for key in sorted(self._work):
            if self._step_batch(*key):
                return True
            self._work.discard(key)
        return False

    def run_until_idle(self) -> int:
        n = 0
        while self.step():
            n += 1
        return n

    def _step_batch(self, case_id: str, batch_id: str) -> bool:
        with self._lock:
            batch = self._load(case_id, batch_id)
            if batch is None or batch["state"] in _TERMINAL_BATCH:
                return False
            stored = next((i for i in batch["items"] if i["state"] == "stored"), None)
            if stored is not None:
                stored["state"] = "probing"
                self._save(batch)
                key = (case_id, batch_id, stored["item_id"])
                self._probing.add(key)
                snapshot = json.loads(json.dumps(batch))
            else:
                ready = next((i for i in batch["items"] if i["state"] == "ready"), None)
                if ready is None:
                    return False
                return self._commit(batch, ready["item_id"])
        try:
            outcome = self._probe(snapshot, self._item(snapshot, key[2]))
        finally:
            self._probing.discard(key)
        with self._lock:
            self._apply_probe(case_id, batch_id, key[2], outcome)
        return True

    # -- opening a batch and receiving files ----------------------------------------------

    def open_batch(self, case: dict[str, Any], body: IntakeBatchCreate) -> dict[str, Any]:
        s = self._settings
        n = len(body.items)
        if n > s.intake_max_items:
            raise ApiError(
                422, "too_many_items", f"A batch holds at most {s.intake_max_items} files."
            )
        total = sum(i.size for i in body.items)
        if total > s.intake_max_batch_bytes:
            raise ApiError(
                413, "batch_too_large", f"A batch holds at most {s.intake_max_batch_bytes} bytes."
            )
        with self._lock:
            case = self._store._fresh(case)
            if n > s.max_case_files - len(exhibit_ids(case)):
                raise ApiError(409, "case_full", f"A case holds at most {s.max_case_files} files.")
            live = [b for b in self.batches(case["case_id"]) if b["state"] in _OPEN_BATCH]
            if len(live) >= s.intake_max_open_batches:
                raise ApiError(
                    409,
                    "too_many_batches",
                    f"A case has at most {s.intake_max_open_batches} open intake batches.",
                )
            return self._create(case["case_id"], body, total)

    def _create(self, case_id: str, body: IntakeBatchCreate, total: int) -> dict[str, Any]:
        now = _now_iso(self._store)
        batch: dict[str, Any] = {
            "version": BATCH_VERSION,
            "batch_id": secrets.token_hex(8),
            "case_id": case_id,
            "created_at": now,
            "updated_at": now,
            "state": "open",
            "items": [
                {
                    "item_id": f"I{k}",
                    "client_name": i.client_name,
                    "size": i.size,
                    "client_sha256": i.sha256,
                    "reader": i.reader_hint,
                    "requested_file_id": i.file_id,
                    "state": "pending_upload",
                }
                for k, i in enumerate(body.items, start=1)
            ],
        }
        d = self._batch_dir(case_id, batch["batch_id"])
        d.mkdir(mode=0o700, parents=True)
        self._save(batch)
        try:
            self._audit("intake_batch_opened", batch, n_items=len(batch["items"]), file_bytes=total)
        except OSError:
            shutil.rmtree(d, ignore_errors=True)
            raise _audit_failed() from None
        for item in batch["items"]:
            if item["size"] > self._settings.max_artifact_bytes:
                self._fail(batch, item, "too_large")
        self._save(batch)
        self._recovered.add(case_id)
        log.info(
            "intake batch opened case=%s batch=%s", SafeStr(case_id), SafeStr(batch["batch_id"])
        )
        return batch

    def begin_upload(self, case_id: str, batch_id: str, item_id: str) -> Path:
        with self._lock:
            batch = self._load(case_id, batch_id)
            if batch is None:
                raise not_found()
            item = self._item(batch, item_id)
            if batch["state"] in _TERMINAL_BATCH or item["state"] != "pending_upload":
                raise ApiError(409, "upload_not_expected", "This item is not waiting for its file.")
            part = self._staged(case_id, batch_id, item_id, "part")
            part.unlink(missing_ok=True)
            item["state"] = "receiving"
            self._receiving.add((case_id, batch_id, item_id))
            self._save(batch)
            return part

    def abort_upload(self, case_id: str, batch_id: str, item_id: str) -> None:
        """The request ended before the whole file arrived: wait for it again."""
        with self._lock:
            self._receiving.discard((case_id, batch_id, item_id))
            batch = self._load(case_id, batch_id)
            self._staged(case_id, batch_id, item_id, "part").unlink(missing_ok=True)
            if batch is None:
                return
            item = self._item(batch, item_id)
            if item["state"] == "receiving":
                item["state"] = "cancelled" if item.get("cancel_requested") else "pending_upload"
                self._save(batch)

    def finish_upload(
        self, case_id: str, batch_id: str, item_id: str, n_bytes: int, digest: str, over: bool
    ) -> dict[str, Any]:
        with self._lock:
            self._receiving.discard((case_id, batch_id, item_id))
            batch = self._load(case_id, batch_id)
            if batch is None:
                raise not_found()
            item = self._item(batch, item_id)
            part = self._staged(case_id, batch_id, item_id, "part")
            if item.get("cancel_requested") or item["state"] != "receiving":
                part.unlink(missing_ok=True)
                if item["state"] == "receiving":
                    item["state"] = "cancelled"
                self._save(batch)
                return batch
            client = item.get("client_sha256")
            if over or n_bytes != item["size"] or (client is not None and client != digest):
                part.unlink(missing_ok=True)
                self._fail(batch, item, "too_large" if over else "digest_mismatch")
                self._save(batch)
                return batch
            self._store_part(batch, item, part, n_bytes, digest)
            return batch

    def _store_part(
        self, batch: dict[str, Any], item: dict[str, Any], part: Path, n_bytes: int, digest: str
    ) -> None:
        case_id, batch_id, item_id = batch["case_id"], batch["batch_id"], item["item_id"]
        bin_path = self._staged(case_id, batch_id, item_id, "bin")
        with part.open("rb") as f:
            head = f.read(8192)
        os.replace(part, bin_path)
        bin_path.chmod(0o400)
        detected = detect_type(head)
        item.update(
            state="stored",
            sha256=digest,
            n_bytes=n_bytes,
            detected_type=detected,
            type_mismatch=_type_mismatch(item["client_name"], detected),
        )
        try:
            self._audit(
                "intake_item_stored",
                batch,
                intake_item_id=item_id,
                file_sha256=digest,
                file_bytes=n_bytes,
                detected_type=detected,
            )
        except OSError:
            self._drop_staged(case_id, batch_id, item_id)
            item.update(state="pending_upload", sha256=None, n_bytes=None)
            self._save(batch)
            raise _audit_failed() from None
        self._save(batch)
        self.kick(case_id, batch_id)

    # -- probing --------------------------------------------------------------------------

    def _probe(self, batch: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        """What the stored bytes are. Runs outside the lock; returns the item's new fields."""
        path = self._staged(batch["case_id"], batch["batch_id"], item["item_id"], "bin")
        try:
            data = path.read_bytes()
        except OSError:
            return {"state": "failed", "failure_code": "digest_mismatch"}
        if sha256_hex(data) != item["sha256"]:
            return {"state": "failed", "failure_code": "digest_mismatch"}
        case = self._store._read(batch["case_id"]) or {"files": []}
        dup = None if item.get("add_separate") else self._duplicate_of(case, batch, item)
        if dup is not None:
            return {"state": "duplicate", "duplicate_of": dup}
        return self._read_as(item, data)

    @staticmethod
    def _duplicate_of(
        case: dict[str, Any], batch: dict[str, Any], item: dict[str, Any]
    ) -> str | None:
        found = _exhibit_shas(case).get(item["sha256"])
        if found is not None:
            return found
        for other in batch["items"]:
            if other["item_id"] == item["item_id"]:
                return None
            if other.get("sha256") == item["sha256"] and other["state"] not in (
                "failed",
                "cancelled",
                "duplicate",
            ):
                return str(other.get("file_id") or other["item_id"])
        return None

    def _read_as(self, item: dict[str, Any], data: bytes) -> dict[str, Any]:
        detected = item["detected_type"]
        reader = item.get("reader")
        if reader is None and detected == "png":
            reader = "image_png"
        if reader is None and detected in _RASTER_TYPES:
            reader = artifact_readers.detect_reader(data).name  # FF02 (a BigTIFF: unsupported)
        if reader is None and detected == "binary" and _is_mp4_video(data):
            reader = "mp4_timing"  # BT02: an MP4 container with a video track
        if reader is None and detected == "binary" and _is_wav(data):
            reader = "audio_wav"  # BT03: a RIFF/WAVE recording
        if reader is None and detected == "text" and _suffix(item["client_name"]) in _SUFFIXES:
            return self._read_message(item, data)
        if reader is None or reader == "unsupported":
            return {"state": "ready", "reader": "unsupported"}
        return self._read_artifact(item, data, reader)

    def _read_artifact(self, item: dict[str, Any], data: bytes, reader: str) -> dict[str, Any]:
        r = artifact_readers.READERS[reader]  # type: ignore[index]
        wanted = {
            "image_png": "png",
            "device_log_csv": "text",
            **{r: fmt for r, fmt in artifact_readers.IMAGE_FORMAT_READERS.items()},
        }.get(reader)
        if wanted is not None and item["detected_type"] != wanted:
            return {"state": "failed", "failure_code": "type_mismatch_refused"}
        if r.needs_declaration and item.get("declaration") is None:
            return {"state": "needs_declaration"}
        if reader == "device_log_csv" and len(data) > self._settings.max_file_bytes:
            return {"state": "failed", "failure_code": "too_large"}
        try:
            artifact_readers.read(r, data, item.get("declaration"))
        except ArtifactReadError:
            return {"state": "failed", "failure_code": "unreadable"}
        return {"state": "ready", "reader": reader}

    def _read_message(self, item: dict[str, Any], data: bytes) -> dict[str, Any]:
        name = item["client_name"]
        ext = _suffix(name)
        if len(data) > self._settings.max_file_bytes:
            return {"state": "failed", "failure_code": "too_large"}
        if ext in _UTF8_SUFFIXES:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                return {"state": "failed", "failure_code": "not_utf8"}
            if ext == ".json":
                try:
                    json.loads(text)
                except json.JSONDecodeError:
                    return {"state": "failed", "failure_code": "invalid_json"}
        mapping = item.get("mapping")
        upload = UploadFile(
            file=io.BytesIO(data),
            filename=name,
            headers=Headers({"content-type": "application/octet-stream"}),
        )
        try:
            preview = asyncio.run(
                parse_preview(upload, self._svc, None if mapping is None else json.dumps(mapping))
            )
        except ApiError as e:
            return self._message_refused(e.code, ext, mapping is not None)
        return {
            "state": "ready",
            "reader": preview.format,
            "preview": preview.model_dump(mode="json"),
        }

    @staticmethod
    def _message_refused(code: str, ext: str, mapped: bool) -> dict[str, Any]:
        if code == "needs_mapping":
            return {"state": "needs_mapping"}
        if code == "payload_too_large":
            return {"state": "failed", "failure_code": "too_large"}
        if code == "unsupported_media_type" or (
            code == "unusable_content" and ext == ".txt" and not mapped
        ):
            # Plain text that is not a chat export: kept unread, never dropped.
            return {"state": "ready", "reader": "unsupported"}
        return {"state": "failed", "failure_code": "unreadable"}

    def _apply_probe(
        self, case_id: str, batch_id: str, item_id: str, outcome: dict[str, Any]
    ) -> None:
        batch = self._load(case_id, batch_id)
        if batch is None:
            return
        item = self._item(batch, item_id)
        if item["state"] != "probing":
            return
        if item.get("cancel_requested") or batch["state"] in _TERMINAL_BATCH:
            item["state"] = "cancelled"
            self._drop_staged(case_id, batch_id, item_id)
            self._save(batch)
            return
        code = outcome.pop("failure_code", None)
        item.update(outcome)
        if item["state"] == "failed":
            self._fail(batch, item, str(code))
        elif item["state"] == "duplicate":
            self._audit_safe(
                "intake_item_duplicate",
                batch,
                intake_item_id=item_id,
                file_sha256=item["sha256"],
                duplicate_of=item["duplicate_of"],
            )
        self._save(batch)

    # -- commit ---------------------------------------------------------------------------

    def _commit(self, batch: dict[str, Any], item_id: str) -> bool:
        """Phase 1 (under the lock): choose the label and write the intent; then finish."""
        item = self._item(batch, item_id)
        case = self._store._read(batch["case_id"])
        if case is None:
            return False
        if item.get("cancel_requested"):
            item["state"] = "cancelled"
            self._drop_staged(batch["case_id"], batch["batch_id"], item_id)
            self._save(batch)
            return True
        taken = exhibit_ids(case)
        requested = item.get("requested_file_id")
        label = requested or _next_label(taken)
        if len(taken) >= self._settings.max_case_files:
            self._fail(batch, item, "case_full")
        elif requested is not None and requested in taken:
            item["state"] = "needs_label"
        elif label is None:
            self._fail(batch, item, "label_unavailable")
        else:
            item.update(state="committing", file_id=label)
            self._save(batch)
            self._finish_commit(case, batch, item)
            return True
        self._save(batch)
        return True

    def _entry(self, item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """The case.json entry for the committed item, and which list it goes in."""
        base = {
            "file_id": item["file_id"],
            "filename": item["client_name"],
            "added_at": _now_iso(self._store),
        }
        reader = item["reader"]
        if reader in artifact_readers.READERS:
            entry = {
                **base,
                "reader": reader,
                "sha256": item["sha256"],
                "n_bytes": item["n_bytes"],
                "media_type": artifact_readers.MEDIA_TYPES[reader],
            }
            if item.get("declaration") is not None:
                entry["declaration"] = item["declaration"]
            return "artifacts", entry
        entry = {**base, "preview": item["preview"]}
        mapping = item["preview"].get("mapping")
        if mapping is not None:
            entry["mapping"] = mapping
            entry["mapping_source"] = item.get("mapping_source") or "examiner"
        return "files", entry

    def _commit_audit(self, item: dict[str, Any], batch: dict[str, Any]) -> None:
        reader = item["reader"]
        fields: dict[str, Any] = {
            "file_id": item["file_id"],
            "file_sha256": item["sha256"],
            "file_bytes": item["n_bytes"],
            "intake_batch_id": batch["batch_id"],
            "intake_item_id": item["item_id"],
        }
        if reader in artifact_readers.READERS:
            fields["reader"] = reader
            fields["artifact_kind"] = artifact_readers.READERS[reader].artifact_kind
        else:
            fields["format"] = reader
            mapping = item["preview"].get("mapping")
            if mapping is not None:
                fields["mapping"] = {k: v for k, v in mapping.items() if v is not None}
                fields["mapping_source"] = item.get("mapping_source") or "examiner"
        if item.get("add_separate") and item.get("separate_of"):
            fields["duplicate_of"] = item["separate_of"]
        self._store._audit.append("case_file_added", case_id=batch["case_id"], **fields)

    def _audited(self, batch: dict[str, Any], item: dict[str, Any]) -> bool:
        return any(
            e.get("event") == "case_file_added"
            and e.get("intake_batch_id") == batch["batch_id"]
            and e.get("intake_item_id") == item["item_id"]
            for e in self._store._audit.entries()
        )

    @staticmethod
    def _place_bytes(
        target: Path, staged: Path, item: dict[str, Any], listed: bool, recovering: bool
    ) -> bool:
        """Phase 2: the bytes at files/E#.bin, written only where nothing is (O_EXCL). False
        when the label holds other bytes: an original, which is never overwritten."""
        if recovering and target.exists():
            if sha256_hex(target.read_bytes()) == item["sha256"]:
                return True
            if listed:
                return False
            # A partial copy left by this item's killed commit (its intent named this label and
            # no entry names the file), so it is not an original: write it again.
            target.unlink()
        try:
            _write_new(target, staged.read_bytes())
        except FileExistsError:
            return False
        return True

    def _finish_commit(
        self,
        case: dict[str, Any],
        batch: dict[str, Any],
        item: dict[str, Any],
        recovering: bool = False,
    ) -> None:
        """Phases 2-5: bytes (never over an original), case.json, audit, committed."""
        case_id, label = batch["case_id"], item["file_id"]
        target = self._store._file_path(case_id, label)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        staged = self._staged(case_id, batch["batch_id"], item["item_id"], "bin")
        listed = label in exhibit_ids(case)
        if not self._place_bytes(target, staged, item, listed, recovering):
            item.update(state="needs_label" if not recovering else "ready", file_id=None)
            self._save(batch)
            return
        added = None
        if not listed:
            key, added = self._entry(item)
            case.setdefault(key, []).append(added)
            case["updated_at"] = added["added_at"]
            self._store._write(case)
        try:
            if not (recovering and self._audited(batch, item)):
                self._commit_audit(item, batch)
        except OSError:
            if added is not None:
                case[key].remove(added)
                self._store._write(case)
                target.unlink(missing_ok=True)
            item.update(state="ready", file_id=None)
            self._save(batch)
            self._work.discard((case_id, batch["batch_id"]))
            log.error("intake commit audit failed item=%s", SafeStr(item["item_id"]))
            return
        item["state"] = "committed"
        item.pop("preview", None)
        self._drop_staged(case_id, batch["batch_id"], item["item_id"])
        self._save(batch)
        log.info("intake item committed case=%s file=%s", SafeStr(case_id), SafeStr(label))

    # -- examiner actions -----------------------------------------------------------------

    def retry(
        self, case_id: str, batch_id: str, item_id: str, body: IntakeRetryRequest
    ) -> dict[str, Any]:
        sent = body.model_fields_set
        with self._lock:
            batch = self._load(case_id, batch_id)
            if batch is None:
                raise not_found()
            item = self._item(batch, item_id)
            if batch["state"] in _TERMINAL_BATCH or item["state"] not in _RETRYABLE:
                raise ApiError(409, "not_retryable", "This item cannot be retried now.")
            if (
                item["state"] == "duplicate"
                and not body.add_separate
                and not (sent - {"add_separate"})
            ):
                raise ApiError(
                    409, "not_retryable", "A duplicate is added only as a separate exhibit."
                )
            self._apply_retry(item, body, sent)
            item["retries"] = int(item.get("retries", 0)) + 1  # LE04 jobs view: attempts
            staged = self._staged(case_id, batch_id, item_id, "bin").exists()
            item["state"] = "stored" if staged else "pending_upload"
            self._save(batch)
            if staged:
                self.kick(case_id, batch_id)
            return batch

    @staticmethod
    def _apply_retry(item: dict[str, Any], body: IntakeRetryRequest, sent: set[str]) -> None:
        if "reader" in sent:
            item["reader"] = body.reader
        if body.reader is not None or body.declaration is not None:
            reader = artifact_readers.READERS[body.reader or item.get("reader") or "unsupported"]
            try:
                item["declaration"] = artifact_readers.check_declaration(reader, body.declaration)
            except ArtifactReadError as e:
                raise ApiError(422, e.code, e.message) from None
        if body.mapping is not None:
            item["mapping"] = body.mapping.model_dump(mode="json")
            item["mapping_source"] = body.mapping_source or "examiner"
        if "file_id" in sent:
            item["requested_file_id"] = body.file_id
        if body.add_separate and item["state"] == "duplicate":
            item["add_separate"] = True
            item["separate_of"] = item.get("duplicate_of")
        item["failure_code"] = None
        item["duplicate_of"] = None

    def _cancel_item(self, batch: dict[str, Any], item: dict[str, Any]) -> bool:
        key = (batch["case_id"], batch["batch_id"], item["item_id"])
        if item["state"] not in _PRE_COMMIT:
            return False
        if item["state"] == "probing" or (item["state"] == "receiving" and key in self._receiving):
            item["cancel_requested"] = True
            return True
        item["state"] = "cancelled"
        self._drop_staged(*key)
        return True

    def cancel_item(self, case_id: str, batch_id: str, item_id: str) -> dict[str, Any]:
        with self._lock:
            batch = self._load(case_id, batch_id)
            if batch is None:
                raise not_found()
            item = self._item(batch, item_id)
            if batch["state"] in _TERMINAL_BATCH or not self._cancel_item(batch, item):
                raise ApiError(409, "not_cancellable", "This item is already committed or closed.")
            self._save(batch)
            self._audit_safe("intake_batch_cancelled", batch, intake_item_id=item_id, n_items=1)
            return batch

    def cancel_batch(self, case_id: str, batch_id: str) -> dict[str, Any]:
        with self._lock:
            batch = self._load(case_id, batch_id)
            if batch is None:
                raise not_found()
            if batch["state"] in _TERMINAL_BATCH:
                raise ApiError(409, "not_cancellable", "This batch is already closed.")
            n = sum(self._cancel_item(batch, i) for i in batch["items"])
            batch["state"] = "cancelled"
            self._save(batch)
            self._audit_safe("intake_batch_cancelled", batch, n_items=n)
            log.info("intake batch cancelled batch=%s", SafeStr(batch_id))
            return batch

    # -- restart --------------------------------------------------------------------------

    def recover(self) -> int:
        """At app start: finish or roll back what a killed process left, in every case."""
        n = 0
        for case_id in self._store._ids():
            n += self.recover_case(case_id)
        return n

    def access(self, case_id: str) -> None:
        """On case access: recover once per process, then abandon idle batches."""
        if case_id not in self._recovered:
            self.recover_case(case_id)
        else:
            with self._lock:
                for batch_id in self._batch_ids(case_id):
                    batch = self._load(case_id, batch_id)
                    if batch is not None:
                        self._abandon_if_idle(batch)

    def recover_case(self, case_id: str) -> int:
        changed = 0
        with self._lock:
            self._recovered.add(case_id)
            case = self._store._read(case_id)
            if case is None:
                return 0
            for batch_id in self._batch_ids(case_id):
                batch = self._load(case_id, batch_id)
                if batch is None or batch["state"] in _TERMINAL_BATCH:
                    continue
                if self._abandon_if_idle(batch):
                    changed += 1
                    continue
                changed += sum(self._recover_item(case, batch, i) for i in batch["items"])
                self._save(batch, touch=False)
                if any(i["state"] in ("stored", "ready") for i in batch["items"]):
                    self.kick(case_id, batch_id)
        return changed

    def _recover_item(
        self, case: dict[str, Any], batch: dict[str, Any], item: dict[str, Any]
    ) -> bool:
        key = (batch["case_id"], batch["batch_id"], item["item_id"])
        state = item["state"]
        if state == "receiving" and key not in self._receiving:
            self._staged(*key, "part").unlink(missing_ok=True)
            item["state"] = "cancelled" if item.get("cancel_requested") else "pending_upload"
        elif state == "probing" and key not in self._probing:
            item["state"] = "stored"
        elif state == "stored":
            self._recheck_stored(batch, item)
        elif state == "committing":
            self._recover_commit(case, batch, item)
        else:
            return False
        log.info("intake item recovered item=%s from=%s", SafeStr(item["item_id"]), SafeStr(state))
        return True

    def _recheck_stored(self, batch: dict[str, Any], item: dict[str, Any]) -> None:
        path = self._staged(batch["case_id"], batch["batch_id"], item["item_id"], "bin")
        try:
            ok = sha256_hex(path.read_bytes()) == item.get("sha256")
        except OSError:
            ok = False
        if not ok:
            self._drop_staged(batch["case_id"], batch["batch_id"], item["item_id"])
            self._fail(batch, item, "digest_mismatch")

    def _recover_commit(
        self, case: dict[str, Any], batch: dict[str, Any], item: dict[str, Any]
    ) -> None:
        target = self._store._file_path(batch["case_id"], item["file_id"])
        staged = self._staged(batch["case_id"], batch["batch_id"], item["item_id"], "bin")
        try:
            on_disk = sha256_hex(target.read_bytes())
        except FileNotFoundError:
            on_disk = None
        if on_disk == item["sha256"] or (on_disk is not None and staged.exists()):
            # The bytes are there (or a partial copy, rewritten from staging): finish.
            self._finish_commit(case, batch, item, recovering=True)
        elif staged.exists():
            item.update(state="ready", file_id=None)
        else:
            self._fail(batch, item, "digest_mismatch")

    def _abandon_if_idle(self, batch: dict[str, Any]) -> bool:
        if batch["state"] in _TERMINAL_BATCH or batch["state"] == "complete":
            return False
        idle = self._store.now() - datetime.fromisoformat(batch["updated_at"])
        if idle < self._settings.intake_idle_abandon:
            return False
        n = 0
        for item in batch["items"]:
            if item["state"] in _PRE_COMMIT:
                item["state"] = "cancelled"
                n += 1
        for p in self._batch_dir(batch["case_id"], batch["batch_id"]).glob("I*.*"):
            p.chmod(0o600)
            p.unlink(missing_ok=True)
        batch["state"] = "abandoned"
        self._save(batch, touch=False)
        self._audit_safe("intake_batch_abandoned", batch, n_items=n)
        log.info("intake batch abandoned batch=%s", SafeStr(batch["batch_id"]))
        return True


# -- HTTP ---------------------------------------------------------------------------------


def intake_runner(request: Request) -> IntakeRunner:
    runner: IntakeRunner = request.app.state.intake
    return runner


Runner = Annotated[IntakeRunner, Depends(intake_runner)]
BatchIdPath = Annotated[str, PathParam(pattern=INTAKE_BATCH_ID_PATTERN)]
ItemIdPath = Annotated[str, PathParam(pattern=INTAKE_ITEM_ID_PATTERN)]


def _names(case: dict[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """Exhibit name -> [(label, sha256)], for name-collision flags."""
    out: dict[str, list[tuple[str, str]]] = {}
    for f in case["files"]:
        out.setdefault(f["filename"], []).append((f["file_id"], f["preview"].get("sha256", "")))
    for a in artifact_entries(case):
        out.setdefault(a["filename"], []).append((a["file_id"], a["sha256"]))
    return out


def _collisions(
    item: dict[str, Any], batch: dict[str, Any], names: dict[str, list[tuple[str, str]]]
) -> list[str]:
    sha = item.get("sha256")
    if sha is None or item["state"] == "cancelled":
        return []
    mine = item.get("file_id")
    out = [lbl for lbl, s in names.get(item["client_name"], []) if s != sha and lbl != mine]
    for other in batch["items"]:
        same = other["client_name"] == item["client_name"] and other["item_id"] != item["item_id"]
        if same and other.get("sha256") not in (None, sha) and other["state"] != "committed":
            out.append(other["item_id"])
    return out


def batch_out(store: CaseStore, batch: dict[str, Any]) -> IntakeBatchOut:
    case = store._read(batch["case_id"]) or {"files": []}
    names = _names(case)
    return IntakeBatchOut(
        batch_id=batch["batch_id"],
        case_id=batch["case_id"],
        state=batch["state"],
        created_at=batch["created_at"],
        updated_at=batch["updated_at"],
        items=[
            IntakeItemOut(
                item_id=i["item_id"],
                client_name=i["client_name"],
                size=i["size"],
                state=i["state"],
                failure_code=i.get("failure_code"),
                sha256=i.get("sha256"),
                n_bytes=i.get("n_bytes"),
                detected_type=i.get("detected_type"),
                type_mismatch=i.get("type_mismatch", False),
                reader=i.get("reader"),
                duplicate_of=i.get("duplicate_of"),
                name_collision=_collisions(i, batch, names),
                requested_file_id=i.get("requested_file_id"),
                file_id=i.get("file_id") if i["state"] in ("committing", "committed") else None,
                upload_needed=i["state"] == "pending_upload",
            )
            for i in batch["items"]
        ],
    )


_INTAKE = "/{case_id}/intake/batches"


@cases_router.post(
    _INTAKE,
    status_code=201,
    response_model=IntakeBatchOut,
    responses=error_responses(400, 404, 409, 413, 422, 500),
    summary="Open an intake batch: one entry per file, then send each file's bytes",
)
def open_intake_batch(
    case_id: CaseIdPath, body: IntakeBatchCreate, store: Store, runner: Runner
) -> IntakeBatchOut:
    case = _get(store, case_id)
    runner.access(case_id)
    return batch_out(store, runner.open_batch(case, body))


@cases_router.get(
    _INTAKE,
    response_model=IntakeBatchListResponse,
    responses=error_responses(400, 404),
    summary="The case's intake batches, oldest first",
)
def list_intake_batches(
    case_id: CaseIdPath, response: Response, store: Store, runner: Runner
) -> IntakeBatchListResponse:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    runner.access(case_id)
    return IntakeBatchListResponse(batches=[batch_out(store, b) for b in runner.batches(case_id)])


@cases_router.get(
    _INTAKE + "/{batch_id}",
    response_model=IntakeBatchOut,
    responses=error_responses(400, 404),
    summary="One intake batch: every item's state (shows which files still need sending)",
)
def get_intake_batch(
    case_id: CaseIdPath, batch_id: BatchIdPath, response: Response, store: Store, runner: Runner
) -> IntakeBatchOut:
    response.headers["Cache-Control"] = "no-store"
    _get(store, case_id)
    runner.access(case_id)
    return batch_out(store, runner.batch(case_id, batch_id))


@cases_router.put(
    _INTAKE + "/{batch_id}/items/{item_id}/content",
    response_model=IntakeBatchOut,
    responses=error_responses(400, 404, 409, 413, 500),
    summary="Send one item's bytes (streamed; SHA-256 checked against the declared digest)",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
        }
    },
)
async def upload_intake_item(
    case_id: CaseIdPath,
    batch_id: BatchIdPath,
    item_id: ItemIdPath,
    request: Request,
    store: Store,
    runner: Runner,
) -> IntakeBatchOut:
    _get(store, case_id)
    runner.access(case_id)
    part = runner.begin_upload(case_id, batch_id, item_id)
    limit = runner._settings.max_artifact_bytes
    h = hashlib.sha256()
    n = 0
    finished = False
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            async for chunk in request.stream():
                n += len(chunk)
                if n > limit:
                    break
                h.update(chunk)
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        finished = True
    except ClientDisconnect:
        pass
    finally:
        if not finished:
            runner.abort_upload(case_id, batch_id, item_id)
    if not finished:
        raise ApiError(400, "upload_incomplete", "The file did not arrive in full; send it again.")
    batch = runner.finish_upload(case_id, batch_id, item_id, n, h.hexdigest(), n > limit)
    return batch_out(store, batch)


@cases_router.post(
    _INTAKE + "/{batch_id}/items/{item_id}/retry",
    response_model=IntakeBatchOut,
    responses=error_responses(400, 404, 409, 422),
    summary="Read an item again (with a mapping, a declaration, unread, or a new label)",
)
def retry_intake_item(
    case_id: CaseIdPath,
    batch_id: BatchIdPath,
    item_id: ItemIdPath,
    body: IntakeRetryRequest,
    store: Store,
    runner: Runner,
) -> IntakeBatchOut:
    _get(store, case_id)
    runner.access(case_id)
    return batch_out(store, runner.retry(case_id, batch_id, item_id, body))


@cases_router.post(
    _INTAKE + "/{batch_id}/items/{item_id}/cancel",
    response_model=IntakeBatchOut,
    responses=error_responses(400, 404, 409),
    summary="Cancel one item before it is committed (its staged bytes are removed)",
)
def cancel_intake_item(
    case_id: CaseIdPath, batch_id: BatchIdPath, item_id: ItemIdPath, store: Store, runner: Runner
) -> IntakeBatchOut:
    _get(store, case_id)
    runner.access(case_id)
    return batch_out(store, runner.cancel_item(case_id, batch_id, item_id))


@cases_router.post(
    _INTAKE + "/{batch_id}/cancel",
    response_model=IntakeBatchOut,
    responses=error_responses(400, 404, 409),
    summary="Cancel the rest of a batch (committed exhibits stay; delete them as usual)",
)
def cancel_intake_batch(
    case_id: CaseIdPath, batch_id: BatchIdPath, store: Store, runner: Runner
) -> IntakeBatchOut:
    _get(store, case_id)
    runner.access(case_id)
    return batch_out(store, runner.cancel_batch(case_id, batch_id))
