"use client";

// LE10: the recording's transcript in the audio inspector, beside the waveform. A transcript is a
// machine derivative of the recording made by a pinned local speech model; a translation is a
// derivative of that transcript. Both stay pending until the examiner approves them, only then
// are they searchable, and each segment is a native sample range: "Open" selects that clip on
// the waveform (the shared `x` key). The original speech is the recording; transcript text and
// translated text are shown in separate, labelled columns. Viewing the text is recorded.
import { useCallback, useEffect, useState } from "react";
import { sampleSeconds } from "@/lib/api/audio";
import { errorText } from "@/lib/api/client";
import { GAP_TEXT, lang, speechApi, STATUS_TEXT, type SpeechExhibit, type SpeechStatus, type SpeechTranscriptSummary, type TranscriptView } from "@/lib/api/speech";
import { Button, ExperimentalNotice } from "@/components/ui";
import s from "./transcript.module.css";

type Range = { start: number; end: number };

export function Transcript({ caseId, fileId, sel, onOpen }: { caseId: string; fileId: string; sel: Range | null; onOpen: (r: Range) => void }) {
  const [status, setStatus] = useState<SpeechStatus | null>(null);
  const [view, setView] = useState<TranscriptView | null>(null);
  const [language, setLanguage] = useState<"es" | "en">("es");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");

  const load = useCallback(() => {
    speechApi
      .status(caseId, fileId)
      .then(setStatus)
      .catch((e: unknown) => setMsg(errorText(e, "The speech status could not be read.")));
  }, [caseId, fileId]);
  useEffect(load, [load]);

  const ex: SpeechExhibit | undefined = status?.exhibits[0];
  const live = ex?.transcripts.filter((t) => t.record.status !== "revoked") ?? [];
  const t: SpeechTranscriptSummary | undefined = live[live.length - 1];
  const rate = ex?.sample_rate ?? 16000;

  const act = async (fn: () => Promise<unknown>, fail: string, done?: string) => {
    setBusy(true);
    setMsg("");
    try {
      await fn();
      if (done) setMsg(done);
      if (view && t) setView(await speechApi.view(caseId, t.record.derivative_id));
      load();
    } catch (e) {
      setMsg(errorText(e, fail));
      load();
    } finally {
      setBusy(false);
    }
  };
  const show = () => t && void act(async () => setView(await speechApi.view(caseId, t.record.derivative_id)), "The transcript could not be shown.");
  const tr = t?.translations.filter((x) => x.record.status !== "revoked").at(-1);
  const shown = view && t && view.transcript.record.derivative_id === t.record.derivative_id ? view : null;

  return (
    <div className={s.root} data-testid="speech-transcript">
      <ExperimentalNotice gate="Machine transcript and translation from pinned local models that have not been evaluated: check every segment against the recording. Not a finding." />
      {status && (
        <dl className={s.facts}>
          <dt>Speech model</dt>
          <dd>{status.asr.state === "available" ? `${status.asr.model_id} @ ${status.asr.revision?.slice(0, 12)}` : status.asr.detail}</dd>
          <dt>Translation</dt>
          <dd>{status.translation.state === "available" ? `${status.translation_pairs.map(([a, b]) => `${lang(a)} to ${lang(b)}`).join(", ")} · ${status.translation.model_id}` : status.translation.detail}</dd>
          <dt>Supported input</dt>
          <dd>
            WAV {status.supported_format.codec}, {status.supported_format.sample_rate} Hz, {status.supported_format.channels} channel
          </dd>
        </dl>
      )}
      {ex && ex.gaps.length > 0 && (
        <table className={s.table} aria-label="Speech coverage gaps" data-testid="speech-gaps">
          <thead>
            <tr>
              <th>Coverage gap</th>
              <th>Reason</th>
            </tr>
          </thead>
          <tbody>
            {ex.gaps.map((g, i) => (
              <tr key={i} data-gap={g.code}>
                <td>{GAP_TEXT[g.code] ?? g.code}</td>
                <td>{g.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {ex?.eligible && !t && (
        <div className={s.row}>
          <label className={s.field}>
            <span>Declared language</span>
            <select value={language} onChange={(e) => setLanguage(e.target.value as "es" | "en")} data-testid="speech-language">
              {status?.languages.map((l) => (
                <option key={l} value={l}>
                  {lang(l)}
                </option>
              ))}
            </select>
          </label>
          <Button small disabled={busy || status?.asr.state !== "available"} onClick={() => void act(() => speechApi.transcribe(caseId, fileId, language), "The recording could not be transcribed.", "Transcript made. Check it against the recording, then approve it.")} data-testid="speech-transcribe">
            Transcribe
          </Button>
        </div>
      )}
      {t && (
        <>
          <dl className={s.facts} data-testid="speech-transcript-facts">
            <dt>Transcript</dt>
            <dd>
              {STATUS_TEXT[t.record.status]} · {t.n_segments} segments · heard {lang(t.detected_language)} (declared {lang(t.declared_language)})
            </dd>
            {tr && (
              <>
                <dt>Translation</dt>
                <dd data-testid="speech-translation-status">
                  {STATUS_TEXT[tr.record.status]} · {lang(tr.source_language)} to {lang(tr.target_language)} · {tr.n_segments} segments
                </dd>
              </>
            )}
            {t.redactions.length > 0 && (
              <>
                <dt>Redacted</dt>
                <dd>
                  {t.redactions.length} interval(s), {t.redacted_segments.length} segment(s) withheld
                </dd>
              </>
            )}
          </dl>
          <div className={s.row}>
            {t.record.status === "pending" && (
              <Button small disabled={busy} onClick={() => void act(() => speechApi.approve(caseId, t.record.derivative_id), "The transcript could not be approved.", "Transcript approved: its segments are searchable.")} data-testid="speech-approve">
                Approve transcript
              </Button>
            )}
            {t.record.status === "approved" && !tr && status?.translation.state === "available" && t.detected_language === "es" && (
              <Button small disabled={busy} onClick={() => void act(() => speechApi.translate(caseId, t.record.derivative_id), "The transcript could not be translated.", "Translation made. Check it, then approve it.")} data-testid="speech-translate">
                Translate to English
              </Button>
            )}
            {tr?.record.status === "pending" && (
              <Button small disabled={busy} onClick={() => void act(() => speechApi.approve(caseId, tr.record.derivative_id), "The translation could not be approved.", "Translation approved: it is searchable.")} data-testid="speech-approve-translation">
                Approve translation
              </Button>
            )}
            {!shown ? (
              <Button small variant="ghost" disabled={busy} onClick={show} data-testid="speech-show">
                Show transcript
              </Button>
            ) : (
              <Button small variant="ghost" onClick={() => setView(null)}>
                Hide text
              </Button>
            )}
            {sel && (
              <Button small variant="ghost" disabled={busy} onClick={() => void act(() => speechApi.redact(caseId, t.record.derivative_id, sel.start, sel.end), "The range could not be redacted.", "Redacted: the segments in this range left search, translation, views and export.")} data-testid="speech-redact">
                Redact the selected range
              </Button>
            )}
            <Button small variant="ghost" disabled={busy} onClick={() => void act(() => speechApi.revoke(caseId, t.record.derivative_id), "The transcript could not be revoked.", "Transcript and its translations revoked.")}>
              Revoke
            </Button>
          </div>
          {!shown && <p className={s.hint}>Showing the text is recorded in the case history.</p>}
        </>
      )}
      {shown && (
        <table className={s.table} aria-label="Transcript segments" data-testid="speech-segments">
          <thead>
            <tr>
              <th>Clip</th>
              <th>Original speech (machine transcript, {lang(shown.transcript.detected_language)})</th>
              {shown.translation && <th>Translation ({lang(shown.translation.target_language)}, machine)</th>}
            </tr>
          </thead>
          <tbody>
            {shown.segments.map((seg) => {
              const loc = seg.ref.locator;
              const r = loc.kind === "audio_range" ? { start: loc.sample_start, end: loc.sample_end } : { start: 0, end: 0 };
              const on = sel !== null && sel.start === r.start && sel.end === r.end;
              return (
                <tr key={seg.index} data-segment={seg.index} aria-current={on ? "true" : undefined}>
                  <td className={s.clip}>
                    <button type="button" className={s.link} onClick={() => onOpen(r)} title={`Samples ${r.start}–${r.end}`}>
                      {sampleSeconds(r.start, rate)}–{sampleSeconds(r.end, rate)} s
                    </button>
                  </td>
                  <td lang={shown.transcript.detected_language} data-kind="transcript">
                    {seg.redacted ? <span className={s.withheld}>Redacted</span> : seg.text}
                  </td>
                  {shown.translation && (
                    <td lang={shown.translation.target_language} data-kind="translation" className={s.translated}>
                      {seg.translation_state === "shown" ? seg.translation : <span className={s.withheld}>{seg.translation_state === "untranslated" ? "No translation" : "Withheld"}</span>}
                      {seg.translation_truncated && <span className={s.withheld}> (may be incomplete)</span>}
                    </td>
                  )}
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {msg && (
        <p role="status" className={s.hint} data-testid="speech-status">
          {msg}
        </p>
      )}
    </div>
  );
}
