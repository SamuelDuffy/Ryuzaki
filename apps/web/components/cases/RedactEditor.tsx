"use client";

// RP10: Redact mode of the detail pane. The item is opened through its audited view (a
// message's text, a record's cells, an image's pixels); the examiner selects text spans, ticks
// fields or drags boxes on the image, then makes a redacted copy. Nothing is kept outside this
// component's memory, and the original is never changed.
import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { artifactsApi, type ArtifactRecordView, type ArtifactRow, type Polygon } from "@/lib/api/artifacts";
import { redactionApi, type Redaction, type TextSpan } from "@/lib/api/redaction";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import r from "./review.module.css";
import x from "./redact.module.css";

export type RedactKind = "message" | "record" | "image";
type Opened =
  | { kind: "message"; text: string; view_sha256: string; truncated: boolean }
  | { kind: "record"; record: ArtifactRecordView }
  | { kind: "image"; url: string; width: number; height: number };
export type Box = { x0: number; y0: number; x1: number; y1: number };

const OPEN_LABEL: Record<RedactKind, string> = {
  message: "Open text to redact",
  record: "Open record to redact",
  image: "Open image to redact",
};

export const boxPolygon = (b: Box): Polygon => ({
  points: [
    { x: b.x0, y: b.y0 },
    { x: b.x1, y: b.y0 },
    { x: b.x1, y: b.y1 },
    { x: b.x0, y: b.y1 },
  ],
});

/** The text split at the chosen spans (UTF-16 offsets = JS string indexes), merged. */
function segments(text: string, spans: TextSpan[]): { t: string; marked: boolean }[] {
  const merged: [number, number][] = [];
  for (const s of [...spans].sort((p, q) => p.start - q.start)) {
    const last = merged[merged.length - 1];
    if (last && s.start <= last[1]) last[1] = Math.max(last[1], s.end);
    else merged.push([s.start, s.end]);
  }
  const out: { t: string; marked: boolean }[] = [];
  let pos = 0;
  for (const [s, end] of merged) {
    if (s > pos) out.push({ t: text.slice(pos, s), marked: false });
    out.push({ t: text.slice(s, end), marked: true });
    pos = end;
  }
  if (pos < text.length) out.push({ t: text.slice(pos), marked: false });
  return out;
}

function Chosen({ label, rows, onRemove }: { label: string; rows: string[]; onRemove: (i: number) => void }) {
  if (!rows.length) return null;
  return (
    <table className={x.checks} aria-label={label}>
      <tbody>
        {rows.map((t, i) => (
          <tr key={`${t}-${i}`}>
            <th scope="row">{t}</th>
            <td>
              <button type="button" className={r.btnQuiet} onClick={() => onRemove(i)}>
                Remove
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function TextPick({ opened, spans, setSpans }: { opened: Extract<Opened, { kind: "message" }>; spans: TextSpan[]; setSpans: (f: (p: TextSpan[]) => TextSpan[]) => void }) {
  const textRef = useRef<HTMLParagraphElement>(null);
  const add = () => {
    const el = textRef.current;
    const s = window.getSelection();
    if (!el || !s || s.rangeCount === 0 || s.isCollapsed) return;
    const range = s.getRangeAt(0);
    if (!el.contains(range.startContainer) || !el.contains(range.endContainer)) return;
    const pre = document.createRange();
    pre.selectNodeContents(el);
    pre.setEnd(range.startContainer, range.startOffset);
    const start = pre.toString().length;
    const end = start + range.toString().length;
    if (end > start) setSpans((p) => [...p, { view_sha256: opened.view_sha256, start, end }]);
    s.removeAllRanges();
  };
  return (
    <>
      <p className={x.text} ref={textRef} data-testid="redact-text">
        {segments(opened.text, spans).map((s, i) => (s.marked ? <mark key={i}>{s.t}</mark> : <span key={i}>{s.t}</span>))}
      </p>
      {opened.truncated && <span className={e.sub}>Only the start of a long message is shown.</span>}
      <div className={r.inline}>
        <button type="button" className={r.btn} onClick={add}>
          Add selected text
        </button>
        <span className={e.sub}>Select text above, then add it.</span>
      </div>
      <Chosen
        label="Text to redact"
        rows={spans.map((s) => `Characters ${s.start}–${s.end}`)}
        onRemove={(i) => setSpans((p) => p.filter((_, j) => j !== i))}
      />
    </>
  );
}

function FieldPick({ record, fields, setFields }: { record: ArtifactRecordView; fields: string[]; setFields: (f: (p: string[]) => string[]) => void }) {
  return (
    <table className={a.cells} aria-label="Fields to redact">
      <tbody>
        {record.cells.map((c, i) => (
          <tr key={`${i}:${c.column}`}>
            <th scope="row">
              <label className={x.pick}>
                <input
                  type="checkbox"
                  aria-label={`Redact ${c.column}`}
                  checked={fields.includes(c.column)}
                  onChange={(ev) => setFields((p) => (ev.target.checked ? [...p, c.column] : p.filter((f) => f !== c.column)))}
                />
                {c.column}
              </label>
            </th>
            <td>{fields.includes(c.column) ? <span className={x.redacted}>Redacted</span> : c.value || "–"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function RegionPick({
  opened,
  fileId,
  boxes,
  setBoxes,
}: {
  opened: Extract<Opened, { kind: "image" }>;
  fileId: string;
  boxes: Box[];
  setBoxes: (f: (p: Box[]) => Box[]) => void;
}) {
  // The drag in progress lives in a ref: pointer events can arrive faster than React renders
  // (a busy main thread runs input before rendering), so a handler reading `drag` state from
  // its render would see the gesture's start, or nothing, and drop the region. The state only
  // mirrors the ref for drawing.
  const held = useRef<Box | null>(null);
  const [drag, setDragState] = useState<Box | null>(null);
  const setDrag = (b: Box | null) => {
    held.current = b;
    setDragState(b);
  };
  const { width: w, height: h } = opened;
  const point = (ev: ReactPointerEvent<SVGSVGElement>) => {
    const rect = ev.currentTarget.getBoundingClientRect();
    const px = ((ev.clientX - rect.left) / rect.width) * w;
    const py = ((ev.clientY - rect.top) / rect.height) * h;
    return { px: Math.min(w, Math.max(0, px)), py: Math.min(h, Math.max(0, py)) };
  };
  const finish = () => {
    const d = held.current;
    if (!d) return;
    // Outward to whole pixels, so the box never shrinks inside what was drawn.
    const b = {
      x0: Math.floor(Math.min(d.x0, d.x1)),
      y0: Math.floor(Math.min(d.y0, d.y1)),
      x1: Math.ceil(Math.max(d.x0, d.x1)),
      y1: Math.ceil(Math.max(d.y0, d.y1)),
    };
    setDrag(null);
    if (b.x1 > b.x0 && b.y1 > b.y0) setBoxes((p) => [...p, b]);
  };
  return (
    <>
      <figure className={a.figure}>
        {/* An object URL of the audited bytes: next/image can't take it. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={opened.url} width={w} height={h} alt={`${fileId} image, to redact`} />
        <svg
          className={`${a.overlay} ${x.draw}`}
          viewBox={`0 0 ${w} ${h}`}
          preserveAspectRatio="none"
          role="img"
          aria-label="Draw regions to redact"
          data-testid="redact-draw"
          onPointerDown={(ev) => {
            const { px, py } = point(ev);
            ev.currentTarget.setPointerCapture(ev.pointerId);
            setDrag({ x0: px, y0: py, x1: px, y1: py });
          }}
          onPointerMove={(ev) => {
            const d = held.current;
            if (!d) return;
            const { px, py } = point(ev);
            setDrag({ ...d, x1: px, y1: py });
          }}
          onPointerUp={finish}
        >
          {[...boxes, ...(drag ? [drag] : [])].map((b, i) => (
            <polygon key={i} points={boxPolygon(b).points.map((p) => `${p.x},${p.y}`).join(" ")} />
          ))}
        </svg>
      </figure>
      <span className={e.sub}>Drag on the image to draw each region. Every pixel a region touches is overwritten.</span>
      <Chosen
        label="Regions to redact"
        rows={boxes.map((b) => `Region x ${b.x0}–${b.x1}, y ${b.y0}–${b.y1} px`)}
        onRemove={(i) => setBoxes((p) => p.filter((_, j) => j !== i))}
      />
    </>
  );
}

export function RedactEditor({
  caseId,
  row,
  kind,
  run,
  busy,
  onMade,
}: {
  caseId: string;
  row: ArtifactRow;
  kind: RedactKind;
  run: (what: string, f: () => Promise<void>) => Promise<void>;
  busy: boolean;
  onMade: (red: Redaction) => void;
}) {
  const [opened, setOpened] = useState<Opened | null>(null);
  const [spans, setSpans] = useState<TextSpan[]>([]);
  const [fields, setFields] = useState<string[]>([]);
  const [boxes, setBoxes] = useState<Box[]>([]);
  const live = useRef(true);
  const url = useRef<string | null>(null);

  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
      if (url.current) URL.revokeObjectURL(url.current);
    };
  }, []);

  const open = () =>
    run("The item could not be opened for redaction.", async () => {
      if (kind === "image") {
        const blob = await artifactsApi.content(caseId, row.ref);
        if (!live.current || !row.dimensions) return;
        url.current = URL.createObjectURL(blob);
        setOpened({ kind: "image", url: url.current, width: row.dimensions.width, height: row.dimensions.height });
        return;
      }
      const view = await artifactsApi.view(caseId, row.ref);
      if (!live.current) return;
      if (view.message) setOpened({ kind: "message", text: view.message.text, view_sha256: view.message.view_sha256, truncated: view.message.truncated });
      else if (view.record) setOpened({ kind: "record", record: view.record });
    });

  const make = () =>
    run("The redacted copy could not be made.", async () => {
      const red = await redactionApi.create(caseId, { ref: row.ref, spans, fields, regions: boxes.map(boxPolygon) });
      if (live.current) onMade(red);
    });

  if (!opened)
    return (
      <div className={e.openRow} data-testid="redact-editor">
        <button type="button" className={r.btn} disabled={busy} onClick={() => void open()}>
          {OPEN_LABEL[kind]}
        </button>
        <span className={e.sub}>Opening is recorded in the case history. The original is never changed.</span>
      </div>
    );
  const ready = spans.length + fields.length + boxes.length > 0;
  return (
    <div className={x.editor} data-testid="redact-editor">
      {opened.kind === "message" && <TextPick opened={opened} spans={spans} setSpans={setSpans} />}
      {opened.kind === "record" && <FieldPick record={opened.record} fields={fields} setFields={setFields} />}
      {opened.kind === "image" && <RegionPick opened={opened} fileId={row.ref.file_id} boxes={boxes} setBoxes={setBoxes} />}
      <div className={r.inline}>
        <button type="button" className={r.btn} disabled={busy || !ready} onClick={() => void make()}>
          Make redacted copy
        </button>
        <span className={e.sub}>The leakage checks run as soon as the copy is made.</span>
      </div>
    </div>
  );
}
