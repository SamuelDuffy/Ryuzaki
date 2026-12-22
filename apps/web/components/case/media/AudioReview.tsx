"use client";

// Analysis > Multimedia examination > Audio (BT03), examiner tooling only. For one WAV exhibit:
//   - format facts (from the file's own chunks) and playback of the original bytes (audited);
//   - a deterministic, versioned waveform and energy overview of a window, fetched on demand
//     (each fetch is recorded as viewed), with zoom and a sample-accurate cursor;
//   - the selected range is the shared `x` key (`E1.<rev>.a0.<start>-<end>`), so an
//     AudioRangeLocator ref opens the exact range, and reload and Back keep it;
//   - the range carries RP05 review state, bookmark and notes (the shared ReviewDetail) and the
//     examiner's possible-discontinuity marks (reason from a closed list);
//   - the examiner's recording-conditions declaration beside the waveform.
// Nothing is detected, scored or flagged here.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { artifactParam, type ArtifactRow } from "@/lib/api/artifacts";
import {
  audioApi,
  parseRangeKey,
  rangeRef,
  reasonText,
  REASONS,
  sampleSeconds,
  type AudioFormat,
  type AudioMarkOut,
  type AudioOverview,
  type AudioRecords,
  type DiscontinuityReason,
  type RecordingConditionsIn,
} from "@/lib/api/audio";
import { ApiError, errorText } from "@/lib/api/client";
import { useWorkspace } from "@/components/cases/workspace";
import { FormatNotes, formatFacts, OriginalPlayer, useFormat } from "@/components/cases/AudioOriginal";
import { ReviewDetail } from "@/components/cases/ReviewDetail";
import { Button, DataTable, EvidenceRef, Facts, HelpTip, Inspector, InspectorSection, Panel, Timestamp, type Column } from "@/components/ui";
import { DeclForm, Field, examClass as x, inputClass } from "../examine/ExamParts";
import s from "./audio.module.css";
import { Transcript } from "./Transcript";

const BUCKETS = 1200;
const W = 1200;
const CH_H = 80;
const ENERGY_H = 28;
type Range = { start: number; end: number };
const STATE_TEXT: Record<string, string> = { reviewed: "Reviewed", needs_follow_up: "Needs follow-up", not_relevant: "Not relevant" };

function rangeLabel(r: Range, rate: number): string {
  return `${r.start}–${r.end} (${sampleSeconds(r.start, rate)}–${sampleSeconds(r.end, rate)} s)`;
}

function Waveform({
  ov,
  fmt,
  cursor,
  sel,
  onCursor,
  onSelect,
}: {
  ov: AudioOverview;
  fmt: AudioFormat;
  cursor: number;
  sel: Range | null;
  onCursor: (n: number) => void;
  onSelect: (r: Range) => void;
}) {
  const n = ov.edges.length - 1;
  const span = ov.sample_end - ov.sample_start;
  const bw = W / n;
  const height = fmt.channels * CH_H + ENERGY_H;
  const xOf = (sample: number) => ((sample - ov.sample_start) / span) * W;
  const drag = useRef<number | null>(null);
  const sampleAt = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const f = Math.min(Math.max((e.clientX - box.left) / box.width, 0), 1);
    return Math.min(ov.sample_start + Math.floor(f * span), ov.sample_end - 1);
  };
  const paths = useMemo(
    () =>
      ov.min.map((mins, c) => {
        const mid = c * CH_H + CH_H / 2;
        const amp = CH_H / 2 - 2;
        return mins
          .map((lo, i) => {
            const hi = ov.max[c]?.[i] ?? lo;
            const xi = (i + 0.5) * bw;
            const y1 = mid - (hi / ov.full_scale) * amp;
            const y2 = mid - (lo / ov.full_scale) * amp;
            return `M${xi.toFixed(2)} ${y1.toFixed(2)}V${Math.max(y2, y1 + 0.6).toFixed(2)}`;
          })
          .join("");
      }),
    [ov, bw],
  );
  const energy = useMemo(() => {
    const top = fmt.channels * CH_H;
    return (ov.rms[0] ?? [])
      .map((_, i) => {
        const r = Math.max(...ov.rms.map((ch) => ch[i] ?? 0));
        const h = Math.min(r, 1) * (ENERGY_H - 2);
        return `M${((i + 0.5) * bw).toFixed(2)} ${(top + ENERGY_H).toFixed(2)}v${(-h).toFixed(2)}`;
      })
      .join("");
  }, [ov, bw, fmt.channels]);
  const inView = (v: number) => v >= ov.sample_start && v <= ov.sample_end;
  return (
    <svg
      className={s.wave}
      viewBox={`0 0 ${W} ${height}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={`Waveform of samples ${ov.sample_start} to ${ov.sample_end}, ${fmt.channels} channel${fmt.channels > 1 ? "s" : ""}, with an energy strip`}
      data-testid="audio-waveform"
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        drag.current = sampleAt(e);
        onCursor(drag.current);
      }}
      onPointerUp={(e) => {
        const a = drag.current;
        drag.current = null;
        if (a === null) return;
        const b = sampleAt(e);
        if (b !== a) onSelect({ start: Math.min(a, b), end: Math.max(a, b) + 1 });
      }}
    >
      {Array.from({ length: fmt.channels }, (_, c) => (
        <line key={`axis${c}`} x1={0} x2={W} y1={c * CH_H + CH_H / 2} y2={c * CH_H + CH_H / 2} className={s.axis} />
      ))}
      {sel && sel.end > ov.sample_start && sel.start < ov.sample_end && (
        <rect
          className={s.sel}
          x={Math.max(xOf(sel.start), 0)}
          width={Math.max(Math.min(xOf(sel.end), W) - Math.max(xOf(sel.start), 0), 1)}
          y={0}
          height={height}
          data-testid="audio-selection"
        />
      )}
      {paths.map((d, c) => (
        <path key={c} d={d} className={s.trace} vectorEffect="non-scaling-stroke" />
      ))}
      <path d={energy} className={s.energy} vectorEffect="non-scaling-stroke" />
      {inView(cursor) && <line className={s.cursor} x1={xOf(cursor)} x2={xOf(cursor)} y1={0} y2={height} vectorEffect="non-scaling-stroke" />}
    </svg>
  );
}

function Conditions({ caseId, fileId, records, onSaved }: { caseId: string; fileId: string; records: AudioRecords | null; onSaved: () => void }) {
  const c = records?.conditions ?? null;
  const blank: RecordingConditionsIn = { device: "", app: "", codec_chain: "", acquisition_notes: "" };
  const [form, setForm] = useState<RecordingConditionsIn>(blank);
  const [editing, setEditing] = useState(false);
  const [msg, setMsg] = useState("");
  const set = (k: keyof RecordingConditionsIn) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: e.target.value }));
  const save = async () => {
    setMsg("");
    try {
      await audioApi.conditions(caseId, fileId, form, c?.revision ?? null);
      setEditing(false);
      onSaved();
    } catch (e) {
      setMsg(e instanceof ApiError && e.code === "audio_conditions_conflict" ? e.message : errorText(e, "The conditions could not be saved."));
    }
  };
  return (
    <Panel
      title="Recording conditions"
      titleId="audio-cond-h"
      meta={c ? `version ${c.revision}` : "not declared"}
      className={s.side}
      data-testid="audio-conditions"
      help={<HelpTip title="Recording conditions">Your declaration of how the recording was made and acquired. It is shown beside the waveform as stated; nothing is checked against it.</HelpTip>}
    >
      {!editing && (
        <>
          {c ? (
            <Facts
              items={[
                ["Device", c.device || "–"],
                ["App", c.app || "–"],
                ["Codec chain", c.codec_chain || "–"],
                ["Acquisition", c.acquisition_notes || "–"],
                ["Declared", <Timestamp key="t" value={c.saved_at} zone="UTC" />],
              ]}
            />
          ) : (
            <p className={x.muted}>No conditions declared for this recording.</p>
          )}
          {records?.conditions_stale && <p className={s.warn}>Declared on other bytes of this exhibit.</p>}
          <Button
            small
            icon="edit"
            onClick={() => {
              setForm(c ? { device: c.device, app: c.app, codec_chain: c.codec_chain, acquisition_notes: c.acquisition_notes } : blank);
              setEditing(true);
            }}
          >
            {c ? "Edit declaration" : "Declare conditions"}
          </Button>
        </>
      )}
      {editing && (
        <DeclForm
          label="Recording conditions"
          onSubmit={() => void save()}
          note="Examiner-declared. Saved with a version; the text never reaches the case history."
          actions={
            <>
              <Button type="submit" variant="primary" small>
                Save
              </Button>
              <Button small variant="ghost" onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </>
          }
        >
          <Field label="Device">
            <input className={inputClass} value={form.device} maxLength={300} onChange={set("device")} />
          </Field>
          <Field label="App">
            <input className={inputClass} value={form.app} maxLength={300} onChange={set("app")} />
          </Field>
          <Field label="Codec chain" wide>
            <input className={inputClass} value={form.codec_chain} maxLength={300} onChange={set("codec_chain")} />
          </Field>
          <Field label="Acquisition notes" wide>
            <textarea className={inputClass} rows={3} value={form.acquisition_notes} maxLength={2000} onChange={set("acquisition_notes")} />
          </Field>
        </DeclForm>
      )}
      {msg && <p role="alert" className={s.error}>{msg}</p>}
    </Panel>
  );
}

export function AudioReview({ row, filename }: { row: ArtifactRow; filename: string }) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const fileId = row.ref.file_id;
  const { fmt, error: fmtError } = useFormat(caseId, fileId);
  const rate = fmt?.sample_rate ?? 1;
  const total = fmt?.n_frames ?? 0;
  const prefix = `${fileId}.${row.ref.parse_revision}.`;
  const xParam = w.loc.params.x ?? "";
  const sel = xParam.startsWith(prefix) ? parseRangeKey(xParam.slice(prefix.length)) : null;
  const selKey = sel ? `${sel.start}-${sel.end}` : "";

  const [shownOv, setShown] = useState(false);
  const [view, setView] = useState<Range | null>(null);
  const [ov, setOv] = useState<AudioOverview | null>(null);
  const [ovError, setOvError] = useState("");
  const [cursor, setCursor] = useState(0);
  const [records, setRecords] = useState<AudioRecords | null>(null);
  const [reason, setReason] = useState<DiscontinuityReason>("pause");
  const [status, setStatus] = useState("");
  const [rangeAid, setRangeAid] = useState<string | null>(null);
  const [rangeErr, setRangeErr] = useState("");
  const [startIn, setStartIn] = useState("");
  const [endIn, setEndIn] = useState("");
  const player = useRef<HTMLAudioElement | null>(null);
  const stopAt = useRef<number | null>(null);

  const loadRecords = useCallback(() => {
    audioApi
      .records(caseId, fileId)
      .then(setRecords)
      .catch((e: unknown) => setStatus(errorText(e, "The examiner records could not be read.")));
  }, [caseId, fileId]);
  useEffect(loadRecords, [loadRecords]);

  // An opened range (URL `x`) shows exactly that range.
  useEffect(() => {
    if (!sel || !fmt) return;
    setStartIn(String(sel.start));
    setEndIn(String(sel.end));
    setCursor(sel.start);
    setView({ start: sel.start, end: sel.end });
    setShown(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selKey, fmt]);

  // The overview of the window, on demand (each read is recorded as viewed).
  const viewKey = view ? `${view.start}-${view.end}` : "";
  useEffect(() => {
    if (!shownOv || !fmt || fmt.waveform !== "available" || !total) return;
    const v = view ?? { start: 0, end: total };
    let live = true;
    setOvError("");
    audioApi
      .overview(caseId, fileId, { start: v.start, end: v.end, buckets: BUCKETS })
      .then((r) => {
        if (!live) return;
        const o = r.result.payload.overview;
        setOv(o ?? null);
        if (!o) setOvError(`No overview: ${r.result.reasons.join(", ")}.`);
      })
      .catch((e: unknown) => live && setOvError(errorText(e, "The overview could not be read.")));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shownOv, viewKey, fmt, caseId, fileId, total]);

  // The selected range's review item id (metadata-only resolve).
  useEffect(() => {
    setRangeAid(null);
    setRangeErr("");
    if (!sel || !fmt) return;
    let live = true;
    audioApi
      .resolve(caseId, rangeRef(row.ref, sel.start, sel.end, rate))
      .then((r) => live && setRangeAid(r.artifact_id))
      .catch((e: unknown) => live && setRangeErr(errorText(e, "This range does not resolve in the recording.")));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selKey, fmt, caseId]);

  const openRange = (r: Range) => w.go({ merge: { x: `${prefix}a0.${r.start}-${r.end}` } });
  const clearRange = () => w.go({ merge: { x: artifactParam(row.ref) } });
  const win = ov ? { start: ov.sample_start, end: ov.sample_end } : { start: 0, end: total };
  const zoom = (factor: number) => {
    const len = Math.min(Math.max(Math.round((win.end - win.start) * factor), 1), total);
    let start = Math.max(Math.min(cursor - Math.floor(len / 2), total - len), 0);
    if (len === total) start = 0;
    setView({ start, end: start + len });
  };
  const step = ov ? Math.max(Math.floor((ov.sample_end - ov.sample_start) / (ov.edges.length - 1)), 1) : 1;
  const onKey = (e: KeyboardEvent) => {
    const mv = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    let next: number | null = null;
    if (mv !== undefined) next = cursor + mv * (e.shiftKey ? step : 1);
    if (e.key === "Home") next = win.start;
    if (e.key === "End") next = win.end - 1;
    if (next === null) return;
    e.preventDefault();
    e.stopPropagation();
    setCursor(Math.min(Math.max(next, 0), total - 1));
  };
  // The bucket under the cursor: exact sample values when a bucket is one sample.
  const at = useMemo(() => {
    if (!ov || cursor < ov.sample_start || cursor >= ov.sample_end) return null;
    let i = 0;
    while (i < ov.edges.length - 2 && (ov.edges[i + 1] ?? 0) <= cursor) i++;
    const a = ov.edges[i] ?? 0;
    const b = ov.edges[i + 1] ?? a + 1;
    return { a, b, vals: ov.min.map((mins, c) => [mins[i], ov.max[c]?.[i]] as const) };
  }, [ov, cursor]);

  const playRange = () => {
    const el = player.current;
    if (!el || !sel) return;
    el.currentTime = sel.start / rate;
    stopAt.current = sel.end / rate;
    void el.play();
  };
  const onTime = (t: number) => {
    if (stopAt.current !== null && t >= stopAt.current) {
      player.current?.pause();
      stopAt.current = null;
    }
    setCursor(Math.min(Math.floor(t * rate), Math.max(total - 1, 0)));
  };

  const applyInputs = () => {
    const a = Number(startIn);
    const b = Number(endIn);
    if (!Number.isInteger(a) || !Number.isInteger(b) || a < 0 || b <= a || b > total) {
      setStatus(`A range is whole samples with 0 ≤ start < end ≤ ${total}.`);
      return;
    }
    setStatus("");
    openRange({ start: a, end: b });
  };
  const mark = async () => {
    if (!sel) return;
    try {
      await audioApi.mark(caseId, fileId, rangeRef(row.ref, sel.start, sel.end, rate), reason);
      setStatus(`Marked ${rangeLabel(sel, rate)} as a possible discontinuity (${reasonText(reason)}).`);
      loadRecords();
    } catch (e) {
      setStatus(errorText(e, "The mark could not be saved."));
    }
  };
  const unmark = async (m: AudioMarkOut) => {
    try {
      await audioApi.unmark(caseId, fileId, m.mark.mark_id);
      loadRecords();
    } catch (e) {
      setStatus(errorText(e, "The mark could not be removed."));
    }
  };

  const locRange = (loc: ArtifactRow["ref"]["locator"]): Range => (loc.kind === "audio_range" ? { start: loc.sample_start, end: loc.sample_end } : { start: 0, end: 0 });
  const markCols: Column<AudioMarkOut>[] = [
    { id: "r", header: "Samples", cell: (m) => `${locRange(m.mark.ref.locator).start}–${locRange(m.mark.ref.locator).end}`, mono: true, nowrap: true, sortValue: (m) => locRange(m.mark.ref.locator).start },
    { id: "t", header: "Seconds", cell: (m) => `${sampleSeconds(locRange(m.mark.ref.locator).start, rate)}–${sampleSeconds(locRange(m.mark.ref.locator).end, rate)}`, mono: true, nowrap: true },
    { id: "why", header: "Reason", cell: (m) => reasonText(m.mark.reason), width: "130px" },
    { id: "st", header: "Status", cell: (m) => (m.stale ? "Exhibit changed" : "Current"), width: "110px" },
    {
      id: "act",
      header: "Actions",
      cell: (m) => (
        <span className={s.actions}>
          <Button small variant="ghost" onClick={() => openRange(locRange(m.mark.ref.locator))} disabled={m.stale}>
            Open
          </Button>
          <Button small variant="ghost" onClick={() => void unmark(m)}>
            Remove
          </Button>
        </span>
      ),
      width: "150px",
    },
  ];
  type RR = AudioRecords["review_ranges"][number];
  const rrCols: Column<RR>[] = [
    { id: "r", header: "Samples", cell: (r) => `${locRange(r.ref.locator).start}–${locRange(r.ref.locator).end}`, mono: true, nowrap: true, sortValue: (r) => locRange(r.ref.locator).start },
    { id: "state", header: "Review", cell: (r) => STATE_TEXT[r.item.state ?? ""] ?? "Unreviewed", width: "130px" },
    { id: "bm", header: "Bookmarked", cell: (r) => (r.item.bookmarked ? "Yes" : "No"), width: "100px" },
    { id: "n", header: "Notes", cell: (r) => r.item.n_notes, align: "end", width: "70px" },
    {
      id: "act",
      header: "Actions",
      cell: (r) => (
        <Button small variant="ghost" onClick={() => openRange(locRange(r.ref.locator))} disabled={r.stale}>
          Open
        </Button>
      ),
      width: "80px",
    },
  ];

  const rangeRow: ArtifactRow | null = sel && rangeAid ? { ...row, ref: rangeRef(row.ref, sel.start, sel.end, rate), artifact_id: rangeAid } : null;

  return (
    <div className={s.root} data-testid="audio-review">
      {fmtError && <p role="alert" className={s.error}>{fmtError}</p>}
      <div className={s.layout}>
        <div className={s.main}>
          <Panel title="Recording" titleId="audio-rec-h" help={<HelpTip title="Recording">Read from the WAV file&apos;s own chunks. Playback is the exhibit&apos;s original bytes.</HelpTip>}>
            {fmt && <Facts items={formatFacts(fmt)} />}
            {fmt && <FormatNotes fmt={fmt} />}
            <OriginalPlayer caseId={caseId} row={row} player={player} onTime={onTime} />
            {sel && (
              <Button small onClick={playRange} data-testid="audio-play-range">
                Play the selected range
              </Button>
            )}
            <p className={s.hint}>Range playback starts and stops on your browser&apos;s clock, so its ends are approximate; the sample positions shown are exact.</p>
          </Panel>

          {fmt?.waveform === "available" && (
            <Panel
              title="Waveform and energy"
              titleId="audio-wave-h"
              meta={ov ? `samples ${ov.sample_start}–${ov.sample_end} · ${ov.edges.length - 1} buckets · overview v${ov.version}` : undefined}
              help={
                <HelpTip title="Waveform and energy">
                  A deterministic reduction of the original samples: each bucket&apos;s minimum and maximum (native values) and RMS level (the strip below). Bucket edges are whole samples. Click or arrow keys move the cursor (Shift for a bucket); drag to select a range. Each overview read is recorded as viewed.
                </HelpTip>
              }
            >
              {!shownOv ? (
                <Button small onClick={() => setShown(true)} data-testid="audio-show-waveform">
                  Show waveform
                </Button>
              ) : (
                <>
                  <div className={s.toolbar} role="group" aria-label="Zoom">
                    <Button small onClick={() => zoom(0.5)} disabled={!ov || win.end - win.start <= 1}>
                      Zoom in
                    </Button>
                    <Button small onClick={() => zoom(2)} disabled={!ov || win.end - win.start >= total}>
                      Zoom out
                    </Button>
                    <Button small onClick={() => setView({ start: 0, end: total })} disabled={!ov}>
                      Whole recording
                    </Button>
                    {sel && (
                      <Button small onClick={() => setView({ start: sel.start, end: sel.end })}>
                        Zoom to range
                      </Button>
                    )}
                  </div>
                  {ovError && <p role="alert" className={s.error}>{ovError}</p>}
                  {ov && (
                    <div
                      className={s.waveBox}
                      tabIndex={0}
                      role="slider"
                      aria-label="Cursor (sample)"
                      aria-valuemin={0}
                      aria-valuemax={total - 1}
                      aria-valuenow={cursor}
                      aria-valuetext={`sample ${cursor}, ${sampleSeconds(cursor, rate)} seconds`}
                      onKeyDown={onKey}
                    >
                      <Waveform ov={ov} fmt={fmt} cursor={cursor} sel={sel} onCursor={setCursor} onSelect={openRange} />
                    </div>
                  )}
                  <p className={s.readout} data-testid="audio-cursor" aria-live="polite">
                    Cursor: sample <b>{cursor}</b> · {sampleSeconds(cursor, rate)} s
                    {at &&
                      (at.b - at.a === 1
                        ? ` · value ${at.vals.map(([lo]) => lo).join(" / ")}`
                        : ` · bucket ${at.a}–${at.b}: ${at.vals.map(([lo, hi]) => `${lo} to ${hi}`).join(" / ")}`)}
                  </p>
                </>
              )}
            </Panel>
          )}

          {fmt?.waveform === "available" && (
            <Panel title="Range" titleId="audio-range-h" help={<HelpTip title="Range">A half-open sample range [start, end) of the recording, its AudioRangeLocator. It is the selection in the URL, so a reference opens it exactly.</HelpTip>}>
              <DeclForm
                label="Sample range"
                onSubmit={applyInputs}
                actions={
                  <>
                    <Button type="submit" small variant="primary">
                      Open range
                    </Button>
                    <Button small onClick={() => setStartIn(String(cursor))}>
                      Start at cursor
                    </Button>
                    <Button small onClick={() => setEndIn(String(cursor + 1))}>
                      End after cursor
                    </Button>
                    {sel && (
                      <Button small variant="ghost" onClick={clearRange}>
                        Clear range
                      </Button>
                    )}
                  </>
                }
              >
                <Field label="Start sample">
                  <input className={inputClass} inputMode="numeric" value={startIn} onChange={(e) => setStartIn(e.target.value)} data-testid="audio-start" />
                </Field>
                <Field label="End sample (exclusive)">
                  <input className={inputClass} inputMode="numeric" value={endIn} onChange={(e) => setEndIn(e.target.value)} data-testid="audio-end" />
                </Field>
              </DeclForm>
              {sel && (
                <div className={s.markRow}>
                  <p className={s.selText} data-testid="audio-range-label">
                    Selected: {rangeLabel(sel, rate)}
                  </p>
                  <label className={s.reason}>
                    <span>Reason</span>
                    <select className={inputClass} value={reason} onChange={(e) => setReason(e.target.value as DiscontinuityReason)} data-testid="audio-reason">
                      {REASONS.map(([k, label]) => (
                        <option key={k} value={k}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <Button small onClick={() => void mark()} disabled={!rangeAid} data-testid="audio-mark">
                    Mark possible discontinuity
                  </Button>
                </div>
              )}
              {rangeErr && <p role="alert" className={s.error}>{rangeErr}</p>}
              <p className={s.hint}>A mark is your observation with its reason. It is not a finding of editing, and nothing proposes one.</p>
            </Panel>
          )}
          {status && (
            <p role="status" className={s.status} data-testid="audio-status">
              {status}
            </p>
          )}

          <Panel title="Possible discontinuities you marked" titleId="audio-marks-h" meta={records ? `${records.marks.length}` : undefined} flush>
            <DataTable
              caption="Possible discontinuities you marked"
              hideCaption
              columns={markCols}
              rows={[...(records?.marks ?? [])]}
              rowKey={(m) => m.mark.mark_id}
              rowAttrs={(m) => ({ "data-mark": m.mark.reason })}
              onOpen={(m) => !m.stale && openRange(locRange(m.mark.ref.locator))}
              empty={<p className={x.muted}>No marks. Select a range and mark it when you hear or see a possible discontinuity.</p>}
            />
          </Panel>
          <Panel title="Ranges with your review" titleId="audio-rr-h" meta={records ? `${records.review_ranges.length}` : undefined} flush>
            <DataTable
              caption="Ranges with a review state, bookmark or note"
              hideCaption
              columns={rrCols}
              rows={[...(records?.review_ranges ?? [])]}
              rowKey={(r) => r.item.artifact_id}
              onOpen={(r) => !r.stale && openRange(locRange(r.ref.locator))}
              empty={<p className={x.muted}>No reviewed ranges yet.</p>}
            />
          </Panel>
        </div>
        <Conditions caseId={caseId} fileId={fileId} records={records} onSaved={loadRecords} />
      </div>

      <Inspector title={`${fileId} ${filename}`} subtitle={sel ? "Audio · selected range" : "Audio"} onClose={() => w.go({ merge: { x: "" } })}>
        <InspectorSection title="Reference">
          <EvidenceRef value={sel ? `${prefix}a0.${sel.start}-${sel.end}` : artifactParam(row.ref)} />
        </InspectorSection>
        {sel && (
          <InspectorSection title="Range">
            <Facts
              items={[
                ["Samples", `${sel.start}–${sel.end} (${sel.end - sel.start} frames)`],
                ["Start", `${sampleSeconds(sel.start, rate)} s`],
                ["End", `${sampleSeconds(sel.end, rate)} s`],
                ["Sample rate", `${rate} Hz`],
              ]}
            />
          </InspectorSection>
        )}
        <InspectorSection title="Transcript" id="transcript">
          <Transcript caseId={caseId} fileId={fileId} sel={sel} onOpen={openRange} />
        </InspectorSection>
        {rangeRow && (
          <InspectorSection title="Review" id="review">
            <ReviewDetail key={rangeRow.artifact_id} caseId={caseId} row={rangeRow} viewed={null} />
          </InspectorSection>
        )}
        {!sel && (
          <InspectorSection title="Source">
            <Facts
              items={[
                ["Exhibit", fileId],
                ["Type", row.media_type ?? "not recorded"],
                ["Bytes", row.n_bytes?.toLocaleString("en-GB") ?? "–"],
                ["SHA-256", <span key="s" className={x.mono}>{row.file_sha256}</span>],
              ]}
            />
            <p className={x.muted}>Select a range to review, bookmark or note it.</p>
          </InspectorSection>
        )}
      </Inspector>
    </div>
  );
}
