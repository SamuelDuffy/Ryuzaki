"use client";

// BT04 (experimental): measure lengths on one scene plane of the shown image. The examiner places
// control points (known plane coordinates), lengths to measure and held-out check lengths on an
// SVG layer in original pixels; the API fits the plane from the controls only and returns each
// length with its 95% interval, or why it was withheld. Nothing is detected in the image.
// Wraps the image figure: `children` are the image and its region overlay.
import { useRef, useState, type MouseEvent, type ReactNode } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRow } from "@/lib/api/artifacts";
import { measureApi, type LengthUnit, type PlaneMeasureDeclaration, type PlaneMeasurePayload } from "@/lib/api/measure";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import s from "./measure.module.css";
import { MeasureResults } from "./MeasureResults";
import { ExperimentalNotice } from "@/components/ui";
import { toolById } from "@/components/case/media/tools";
import { ControlsTable, SegmentsTable, type Check, type Control, type Length, type Px, type Segment } from "./MeasureTables";

type Mode = "control" | "length" | "check";
type Settings = { unit: LengthUnit; sigma: string; controlSigma: string; distortion: string };
type Outcome = { payload: PlaneMeasurePayload; status: string; reasons: string[] };

const UNITS: LengthUnit[] = ["mm", "cm", "m", "in", "ft"];
const MODES: [Mode, string][] = [
  ["control", "Control point"],
  ["length", "Length"],
  ["check", "Check length"],
];

const num = (v: string) => (v.trim() === "" ? NaN : Number(v));
/** Placement sigma: the examiner's value, or one screen pixel in image pixels (at least 1). */
const sigmaOf = (st: Settings, auto: number) => (st.sigma.trim() === "" ? auto : num(st.sigma));

type Draft = { st: Settings; auto: number; controls: Control[]; lengths: Length[]; checks: Check[] };

function ready({ st, auto, controls, lengths, checks }: Draft): boolean {
  if (lengths.length + checks.length === 0) return false;
  if (controls.some((c) => !Number.isFinite(num(c.x)) || !Number.isFinite(num(c.y)))) return false;
  if (checks.some((c) => !(num(c.known) > 0) || !(num(c.tolerance) >= 0))) return false;
  return sigmaOf(st, auto) > 0 && num(st.controlSigma) >= 0 && (st.distortion.trim() === "" || num(st.distortion) >= 0);
}

function declaration({ st, auto, controls, lengths, checks }: Draft): PlaneMeasureDeclaration {
  return {
    unit: st.unit,
    placement_sigma_px: sigmaOf(st, auto),
    control_sigma: num(st.controlSigma),
    distortion: st.distortion.trim() === "" ? null : { max_displacement_px: num(st.distortion), basis: "examiner_estimate" },
    controls: controls.map((c) => ({ point_id: c.id, at: c.at, x: num(c.x), y: num(c.y) })),
    measurements: lengths.map((l) => ({ measurement_id: l.id, start: l.start, end: l.end, membership: l.membership })),
    checks: checks.map((c) => ({ check_id: c.id, start: c.start, end: c.end, known_length: num(c.known), known_tolerance: num(c.tolerance) })),
  };
}

function Layer({
  width,
  height,
  mode,
  controls,
  segments,
  pending,
  onPlace,
}: {
  width: number;
  height: number;
  mode: Mode;
  controls: Control[];
  segments: [Segment, "length" | "check"][];
  pending: Px | null;
  /** The placed point and the image pixels per screen pixel at the shown size. */
  onPlace: (p: Px, scale: number) => void;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const mark = 0.006 * Math.max(width, height);
  const click = (ev: MouseEvent<SVGSVGElement>) => {
    const r = svg.current?.getBoundingClientRect();
    if (!r?.width || !r.height) return;
    onPlace(
      {
        x: Math.min(width, Math.max(0, Math.round(((ev.clientX - r.left) / r.width) * width))),
        y: Math.min(height, Math.max(0, Math.round(((ev.clientY - r.top) / r.height) * height))),
      },
      width / r.width,
    );
  };
  const label = MODES.find(([k]) => k === mode)?.[1].toLowerCase() ?? "";
  return (
    <svg
      ref={svg}
      className={s.layer}
      viewBox={`0 0 ${width} ${height}`}
      preserveAspectRatio="none"
      onClick={click}
      role="application"
      aria-label={`Measure layer: click to place a ${label}`}
      data-testid="measure-layer"
    >
      {segments.map(([g, kind]) => (
        <g key={g.id} className={kind === "check" ? s.check : s.length}>
          <line x1={g.start.x} y1={g.start.y} x2={g.end.x} y2={g.end.y} />
          <circle cx={g.start.x} cy={g.start.y} r={mark} />
          <circle cx={g.end.x} cy={g.end.y} r={mark} />
        </g>
      ))}
      {controls.map((c) => (
        <rect key={c.id} className={s.control} x={c.at.x - mark} y={c.at.y - mark} width={2 * mark} height={2 * mark} />
      ))}
      {pending && <circle className={s.pending} cx={pending.x} cy={pending.y} r={mark} />}
    </svg>
  );
}

function SettingsForm({ st, auto, onChange }: { st: Settings; auto: number; onChange: (patch: Partial<Settings>) => void }) {
  return (
    <div className={s.grid}>
      <label className={m.field}>
        Unit
        <select value={st.unit} onChange={(x) => onChange({ unit: x.target.value as LengthUnit })}>
          {UNITS.map((u) => (
            <option key={u}>{u}</option>
          ))}
        </select>
      </label>
      <label className={m.field}>
        Placement σ (px)
        <input
          className={s.num}
          type="number"
          min="0"
          step="any"
          placeholder={`auto ${auto}`}
          title="Blank: one screen pixel at the shown size, in image pixels (at least 1)"
          value={st.sigma}
          onChange={(x) => onChange({ sigma: x.target.value })}
        />
      </label>
      <label className={m.field}>
        Coordinate σ ({st.unit})
        <input className={s.num} type="number" min="0" step="any" value={st.controlSigma} onChange={(x) => onChange({ controlSigma: x.target.value })} />
      </label>
      <label className={m.field}>
        Distortion bound (px)
        <input
          className={s.num}
          type="number"
          min="0"
          step="any"
          placeholder="not declared"
          value={st.distortion}
          onChange={(x) => onChange({ distortion: x.target.value })}
        />
      </label>
    </div>
  );
}

const patchById =
  <T extends { id: string }>(id: string, patch: Partial<T>) =>
  (xs: T[]) =>
    xs.map((x) => (x.id === id ? { ...x, ...patch } : x));

export function MeasureTool({
  caseId,
  row,
  width,
  height,
  children,
  initiallyOpen = false,
}: {
  caseId: string;
  row: ArtifactRow;
  width: number;
  height: number;
  children: ReactNode;
  initiallyOpen?: boolean;
}) {
  const [open, setOpen] = useState(initiallyOpen);
  const [mode, setMode] = useState<Mode>("control");
  const [controls, setControls] = useState<Control[]>([]);
  const [lengths, setLengths] = useState<Length[]>([]);
  const [checks, setChecks] = useState<Check[]>([]);
  const [pending, setPending] = useState<Px | null>(null);
  const [st, setSt] = useState<Settings>({ unit: "mm", sigma: "", controlSigma: "0", distortion: "" });
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [scale, setScale] = useState(1);
  const auto = Math.max(1, Math.round(scale * 10) / 10);
  const seq = useRef({ c: 0, m: 0, k: 0 });

  // Any change to the declaration makes a shown result stale: it is dropped.
  const stale = () => {
    setOutcome(null);
    setError(null);
  };

  const place = (p: Px, shown: number) => {
    stale();
    setScale(shown);
    if (mode === "control") return setControls((xs) => [...xs, { id: `c${++seq.current.c}`, at: p, x: "", y: "" }]);
    if (!pending) return setPending(p);
    if (pending.x === p.x && pending.y === p.y) return;
    if (mode === "length") setLengths((xs) => [...xs, { id: `m${++seq.current.m}`, start: pending, end: p, membership: "unknown" }]);
    else setChecks((xs) => [...xs, { id: `k${++seq.current.k}`, start: pending, end: p, known: "", tolerance: "0" }]);
    setPending(null);
  };

  const remove = (id: string) => {
    setControls((xs) => xs.filter((x) => x.id !== id));
    setLengths((xs) => xs.filter((x) => x.id !== id));
    setChecks((xs) => xs.filter((x) => x.id !== id));
    stale();
  };

  const clear = () => {
    setControls([]);
    setLengths([]);
    setChecks([]);
    setPending(null);
    stale();
  };

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await measureApi.plane(caseId, row.ref, declaration({ st, auto, controls, lengths, checks }));
      setOutcome({ payload: res.result.payload, status: res.result.status, reasons: res.result.reasons });
    } catch (err) {
      setError(errorText(err, "The measurement could not be computed."));
    } finally {
      setBusy(false);
    }
  };

  const segments: [Segment, "length" | "check"][] = [...lengths.map((l): [Segment, "length"] => [l, "length"]), ...checks.map((c): [Segment, "check"] => [c, "check"])];
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

  return (
    <>
      <figure className={a.figure}>
        {children}
        {open && <Layer width={width} height={height} mode={mode} controls={controls} segments={segments} pending={pending} onPlace={place} />}
      </figure>
      <section className={s.tool} aria-label="Measure (experimental)" data-testid="measure-tool">
        <ExperimentalNotice gate={toolById("plane").gate ?? ""} />
        <div className={s.head}>
          <button type="button" className={e.action} aria-pressed={open} onClick={() => setOpen((v) => !v)}>
            {open ? "Close measure" : "Measure"}
          </button>
        </div>
        {open && (
          <>
            <p className={s.note}>
              Lengths on one flat plane, from control points whose plane coordinates you know. Check lengths are held out of the fit. A measurement under your
              declarations, not a conclusion.
            </p>
            <div className={s.modes} role="radiogroup" aria-label="Place">
              {MODES.map(([k, label]) => (
                <label key={k} className={s.mode}>
                  <input
                    type="radio"
                    name={`measure-mode-${row.ref.file_id}`}
                    checked={mode === k}
                    onChange={() => {
                      setMode(k);
                      setPending(null);
                    }}
                  />
                  {label}
                </label>
              ))}
            </div>
            {pending && <p className={s.note}>Click the second endpoint.</p>}
            <SettingsForm
              st={st}
              auto={auto}
              onChange={(patch) => {
                setSt((x) => ({ ...x, ...patch }));
                stale();
              }}
            />
            {controls.length > 0 && (
              <ControlsTable
                controls={controls}
                unit={st.unit}
                onEdit={(id, patch) => {
                  setControls(patchById(id, patch));
                  stale();
                }}
                onRemove={remove}
              />
            )}
            {lengths.length + checks.length > 0 && (
              <SegmentsTable
                lengths={lengths}
                checks={checks}
                onLength={(id, patch) => {
                  setLengths(patchById(id, patch));
                  stale();
                }}
                onCheck={(id, patch) => {
                  setChecks(patchById(id, patch));
                  stale();
                }}
                onRemove={remove}
              />
            )}
            <div className={s.actions}>
              <button type="button" className={e.action} disabled={busy || !ready({ st, auto, controls, lengths, checks })} onClick={() => void run()}>
                {busy ? "Computing…" : "Compute"}
              </button>
              <button type="button" className={a.pivot} onClick={clear}>
                Clear points
              </button>
              <span className={m.small}>
                {plural(controls.length, "control")} · {plural(lengths.length, "length")} · {plural(checks.length, "check")}
              </span>
            </div>
            {error && (
              <p className={e.warn} role="alert">
                {error}
              </p>
            )}
            {outcome && <MeasureResults payload={outcome.payload} status={outcome.status} reasons={outcome.reasons} />}
          </>
        )}
      </section>
    </>
  );
}
