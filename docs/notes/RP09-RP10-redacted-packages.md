# RP09 + RP10: approved redacted copies in exhibit packages

Builds on RP09 (exhibit builder, `docs/notes/RP09.md`) and RP10 (`docs/notes/RP10.md`, which
exposes `redaction.approved_package()` for this). Branch base: `origin/rp10-redaction`.

## What was built

- **Builder.** An item with an approved, still-kept redacted copy gets a "Redacted copy" tick
  (one per copy, labelled "redacted copy — not the original") beside Original and Preview. Ticks
  default off. A note says what the package will carry and that a failed check stops the build.
  The plan route lists `redacted_copies` per item (metadata only; pending and revoked copies are
  not offered).
- **Request.** `include_redacted: [derivative_id]` on `POST /exhibit-packages`. Each copy must
  be of an item in the selection (422 `include_not_selected`).
- **Checks re-run at build.** Each copy goes through `redaction.approved_package`, so its
  leakage checks run again against the original. A failure blocks the whole build with 409
  `redacted_check_failed`, naming the copy (first 12 characters) and the failed check ids; a copy
  that is not approved, revoked or whose bytes changed gives 409 `redacted_not_included` with the
  reason. Nothing is recorded for a blocked build. The builder shows the message in its alert.
- **Package files** (under `derivatives/`, listed in the manifest `files` and `SHA256SUMS`):
  - `<E#>-redacted-<id12>.txt|.json|.png`: the redacted bytes exactly as kept (message text,
    record cells, PNG).
  - `<E#>-redacted-<id12>.redaction.json`: canonical JSON with the original's file id, SHA-256 and
    reading revision, the redaction instructions (offsets, column names, polygons: never values),
    the leakage report (with its `report_sha256`), the derivative record fields, and the
    `derivative_approved` trail entry (position and hash). It never holds the content.
- **Manifest.** The item's derivatives gain a `redacted` entry with a `redaction` block (label,
  target, original id and hash, instruction count, report hash, check revision and count, passed,
  sidecar path and hash, approval position and trail ref). `policy.n_redacted` counts copies; the
  `exhibit_package_created` entry carries `n_redacted` (history sentence updated). The label is the
  fixed string "Redacted copy — not the original".
- **Viewer.** Each copy is shown under that label with its origin hash, check result, report
  hash, approval and the sidecar link: text and record copies as escaped text, an image copy as
  an inline image. The original is shown only when it was separately ticked (and then under its
  own "Original exhibit bytes" caption); a message original is never rendered.
- **Verifier** (`exhibit_verify`, still stdlib only). A new check `redacted` appears when the
  package holds copies. It checks per copy: the fixed label, the bytes against the hash, the
  hash differs from the original's, the manifest and sidecar agree on the original's hash, the
  report passed and matches its hash, instructions and approval are present and equal in both,
  the sidecar is canonical. It also fails when any `originals/` file is present for an exhibit
  that no item opted in. The payload check already covers the new files as manifest entries.

## Decisions

- **Original never implied.** Including a redacted copy never includes the original; the two are
  separate ticks and the verifier fails an original nobody ticked.
- **Failure blocks, never skips.** A silent drop of a failed copy would hand the examiner a
  package that is not the one they chose.
- **Edits to RP10/RP09 internals.** None to RP10's files. `exhibit_package.py` reads RP10's
  storage helpers (`_read_meta`, `_kept`, `_MEDIA`) the way it already reads `_kept_bytes`. New
  wire types are in RP09's `transport_exhibit.py`; `CaseEvent.n_redacted` is one field in
  `transport.py`. No `schemas/*.py` module was edited. OpenAPI and `schema.d.ts` regenerated.
- **Determinism.** Same case state and request give the same ZIP. The checks' re-run rewrites
  only RP10's own report file, with no time in it.
- **"No message text" wording.** A package with message copies still says in the viewer that any
  text in them is the redacted text; `contains_message_text` stays about original bytes.

## Known limits

- The plan lists approved copies but does not run their checks (that would cost a full re-read
  per copy); a failure shows when "Create package" is pressed.
- Value matching is RP10's (literal, case-folded): a differently written value is not caught.
- An image copy is inlined as PNG only; a record copy is shown as pretty-printed JSON.
- A copy made from a whole exhibit (all messages) is not offered; RP10 makes one copy per
  artifact, and each selected item carries its own.

## Tests

- `tests/w1_g_api/test_exhibit_redacted.py` (7): plan offers only approved copies; a package with
  a redacted text, record and image (labels, hashes, sidecar, approval refs, no originals, the
  planted secrets absent from every file and from the raw ZIP, viewer, verifier, history count);
  byte-identical rebuild on a fresh app; original only when separately ticked and an unticked
  original fails the verifier; a failed check (and a changed copy) blocks with its reason and
  records nothing; refusals; the verifier names a changed sidecar and a consistent rewrite fails
  the `redacted` check.
- `apps/web/e2e/case-exhibit-builder.spec.ts` (+1 test, live API): four approved copies offered
  with labels and the note; one weakened after approval blocks Create package with its reason and
  records nothing; the other three build; the offline verifier passes with the recorded hash;
  no originals, the planted word in no file; the viewer, reopened offline, shows three labelled
  copies and no original. With `RP_GALLERY=<dir>` it writes `RP10-builder-redacted` and
  `RP10-viewer-redacted`.

## For Codex evaluation

Nothing statistical: no model, metric or threshold is involved.
