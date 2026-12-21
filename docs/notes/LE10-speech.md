# LE10 / gap 1: speech-to-text and translation (demo milestone M2)

Branch `w7-asr`. Plan: docs/roadmap/competitor-gaps.md, row "1 · Speech-to-text and translation",
plus LE10 in lab-and-examination.md (speech and translation only; OCR is RP04's).

## What was built

- **Contracts** (`packages/core/ryuzaki_core/schemas/speech.py`, new module, `speech-v1`):
  - `TranscriptSidecar`: segments on native samples, the declared and heard languages, and the
    engine (runtime, its version, model id, revision and weights SHA-256);
  - `TranslationSidecar`: one text per transcript segment index, plus the withheld (redacted)
    and untranslated segment indexes;
  - `SpeechRedaction` and the closed `CoverageCode` list.
  - One supported format: WAV `pcm_s16le`, 16 kHz, mono. One pair: Spanish to English.
- **Runtime adapters, registered in the model registry** (`apps/api/ryuzaki_api/model_runtime/`):
  - `asr.py`: `WhisperCliRuntime` runs the whisper.cpp CLI on the pinned weights only.
    - The pin is `RYUZAKI_ASR_REVISION`, resolved to one `registry.json` entry, which must be
      installed and stamp-verified. The CLI is `RYUZAKI_ASR_CLI`.
    - It runs with `-l auto -nf -np -oj`, its environment is PATH only, and its output is
      discarded. Its version is recorded as the CLI's SHA-256.
  - `translation.py`: `ChatTranslator` makes one request per segment through the existing pinned
    `LoopbackChatClient`, which re-verifies the pin on every call.
    - It has its own settings, `RYUZAKI_TRANSLATION_ENDPOINT` and
      `RYUZAKI_TRANSLATION_REVISION`, separate from the agent's.
  - `registry.json`: a new entry, `ggerganov/whisper.cpp` `ggml-base.bin` at
    `5359861c739e955e79d9a303bcbc70fb988958b1` (MIT, multilingual base). I read the revision,
    SHA-256 and size from the Hugging Face API on 2026-12-20 and downloaded nothing. Its status is
    `unevaluated`.
  - The Settings > Models "turn on" steps now name the whisper CLI for non-GGUF weights.
  - Fakes: `fake_whisper_cli.py` (its transcript is scripted in a `ryfk` chunk of the synthetic
    WAV) and `fake_speech.py` (a test registry with verified tiny "weights", plus a `FakeRuntime`
    answering from a glossary). `FakeRuntime` gained a `respond` hook.
- **Derivatives** (`speech.py`, in the RP04 derivative store):
  - `DerivativeRecord.kind` adds `text_transcript` and `text_translation`. The record adds
    `language` and `source_derivative_id`.
  - Both kinds start pending and are approved and revoked through the store's own routes.
  - A translation can be approved only while its transcript is approved. Revoking a transcript
    revokes its translations.
- **Routes** (all no-store; text only through the audited view):
  - `GET /speech`
  - `POST /exhibits/{f}/transcribe`
  - `POST /speech/{id}/translate`
  - `POST /speech/{id}/view` (`content_viewed`, kind `speech_transcript`)
  - `POST /speech/{id}/redactions`
  - `POST /speech/{id}/export` (`case_exported`)
  - ER07: all six are refused during a review session.
- **Coverage gaps**, visible per exhibit and recorded as `speech_coverage_gap` (codes only):
  - `codec_unsupported`, `sample_rate_unsupported`, `channels_unsupported`, `no_frames` and
    `recording_unreadable`;
  - `language_mismatch` (the model heard another language than declared: no transcript is kept)
    and `language_undetermined`;
  - `no_speech`;
  - `segment_out_of_range` (model segments outside the file are dropped and counted);
  - `language_pair_unsupported`.
- **Search (RP04)**:
  - Approved transcripts and translations are indexed one unit per segment, as fields
    `text_transcript` and `text_translation`, match sources `derivative:text_transcript` and
    `derivative:text_translation`.
  - A hit's `ref` is the recording's row. `segment_ref` is the original clip (an
    `AudioRangeLocator` ref that resolves through `/artifacts/resolve`), with `segment_index` and
    the provenance (language, and for a translation its source transcript).
  - Index units are keyed by (artifact, field, segment), because one recording has many segments.
- **Redaction and revocation**:
  - A redacted interval withholds every segment it touches from the index, every stored run that
    hit it, translation input, the view and export.
  - A revoked transcript, and its translations, leave the index at once (RP04's path).
- **UI**:
  - The audio inspector (Analysis > Multimedia examination > Audio) has a "Transcript" section
    beside the waveform, with an EXPERIMENTAL notice. It shows:
    - the runtimes and supported input;
    - the coverage gaps table;
    - transcribe (with the declared language), approve, translate, approve translation,
      show/hide text (audited), redact the selected range, and revoke;
    - a segment table with separate labelled columns: "Original speech (machine transcript,
      Spanish)" and "Translation (English, machine)", each with its `lang`. Each segment's clip
      link selects that range on the waveform.
  - Search: transcript and translation hits are named "Speech transcript (machine, derivative)"
    and "Translation of speech (machine, derivative)", with "Open the original clip" going to
    the exact sample range.
  - Registry: `within` entry `speech-transcript` (experimental, with its gate).

## Decisions

- **The CLI rather than whisper-server.** The server does not report which model it loaded. The
  CLI is handed the verified weights path, so the pin holds by construction.
- **One format, no resampling.** At 16 kHz, model milliseconds map to native samples exactly
  (1 ms = 16 samples).
- **No transcript on a wrong language.** The model is run with `-l auto`. If it reports another
  language than declared, the result is a gap rather than a transcript.
- **Translation with the chat runtime.** It goes through a separate registry pin. No dedicated
  translation model was registered, so its revision must name a registered GGUF entry (for
  example the Qwen entry).
- **Redaction drops stored runs.** Stored search runs that hit a redacted transcript are deleted,
  not marked stale, so no stored span points into a redacted interval. The audit trail keeps
  their hashes.
- **Live e2e API.** `scripts/e2e_live_api.py` now always installs the fake speech runtimes.
  `demo_offline.offline(loopback_port=...)` allows exactly one connection, to the in-process fake
  translation runtime on 127.0.0.1.

## Gate and limits

- **No evaluation.** No word error rate, translation quality, latency or language-ID numbers
  exist. Both models are `unevaluated`. The UI says so and treats every output as a derivative
  to check, never a finding.
- **Narrow input.**
  - Video PTS is not covered (audio WAV only).
  - Other WAV formats are gaps, not converted.
  - Translation is Spanish to English only.
- **Not built:**
  - examiner corrections of segment text (LE10 asks to preserve them);
  - OCR language and quality flags;
  - `text_translation` in the ER09 dependency graph (`DerivedKind` is a shared contract).
- **Export.** It is this module's own route; the RP09 exhibit package does not include
  transcripts yet.
- **Regenerated schemas.** `openapi.json` and `schema.d.ts` on main were stale (the BT03 audio
  routes were missing, among others). Regenerating them adds more than this lane's types.

## To run real models locally (needs owner approval: downloads weights)

    uv run python scripts/models.py fetch ggerganov/whisper.cpp --revision 5359861c739e955e79d9a303bcbc70fb988958b1
    # then: RYUZAKI_ASR_CLI=<path to whisper-cli> RYUZAKI_ASR_REVISION=5359861c739e955e79d9a303bcbc70fb988958b1
    # translation: serve a registered GGUF on loopback (see Settings > Models) and set
    # RYUZAKI_TRANSLATION_ENDPOINT=http://127.0.0.1:<port> RYUZAKI_TRANSLATION_REVISION=<its revision>

## Tests

    uv run pytest tests/speech tests/w1_g_api/test_review_sessions.py tests/w1_g_api/test_case_search.py
    cd apps/web && E2E_PORT=2301 E2E_API_PORT=2311 npx playwright test e2e/case-speech.spec.ts --workers=2

- **Fixtures.** `uv run python scripts/make_speech_fixtures.py` writes
  `tests/fixtures/synthetic_only/speech`: generated tones with an invented scripted transcript,
  and the glossary.
- **Screenshots.** Set `CASE_SHOTS=<dir>` for them (opt-in).
