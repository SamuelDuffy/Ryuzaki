"use client";

// W3-D run dashboard (?id=<run_id>). Everything is read from the run's committed files through
// the read-only /v1/research API; the page computes no rates of its own. Large files (curves.json,
// the histogram aggregate of predictions.parquet) load only when asked.
import { studyOf } from "@/lib/researchCatalog";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  STRATUM_LABELS,
  comparators,
  count,
  fmt,
  indexMetrics,
  isAvailable,
  metricKeys,
  mpsLabel,
  parseSlice,
  primarySpec,
  research,
  runPath,
  sliceAxes,
  type Curve,
  type CurvesFile,
  type FusionFile,
  type MetricsFile,
  type ScoreHistograms,
} from "@/lib/research";
import { Card, Ci, Loading, MetricValue, Num, Source } from "../ui";
import styles from "../workbench.module.css";

type Json = Record<string, unknown>;
interface RunData {
  files: string[];
  manifest: Json | null;
  metrics: MetricsFile | null;
  population: Json | null;
  fusion: FusionFile | null;
}

const METRIC_LABELS: Record<string, string> = {
  tpr_at_fpr_0p05: "TPR at FPR ≤ 5%",
  tpr_at_fpr_0p01: "TPR at FPR ≤ 1% (exploratory)",
  roc_auc: "ROC-AUC",
  pr_auc: "PR-AUC",
  eer: "Equal error rate",
  base_rate: "Positive base rate",
};
const label = (k: string) => METRIC_LABELS[k] ?? k;
const stratum = (s: string) => STRATUM_LABELS[s] ?? s.replaceAll("_", " ");

async function optional<T>(present: boolean, load: () => Promise<T>): Promise<T | null> {
  return present ? load() : null;
}

function Provenance({ runId, manifest }: { runId: string; manifest: Json | null }) {
  const src = runPath(runId, "manifest.json");
  if (!manifest) return <p className="hint">No manifest.json in this run: provenance unavailable.</p>;
  const rows: [string, string][] = [];
  for (const [k, v] of Object.entries(manifest)) {
    if (v === null || v === undefined) rows.push([k, "not recorded"]);
    else if (typeof v === "object") {
      for (const [k2, v2] of Object.entries(v as Json)) rows.push([`${k} · ${k2}`, typeof v2 === "object" ? JSON.stringify(v2) : String(v2)]);
    } else rows.push([k, String(v)]);
  }
  return (
    <details className={styles.drawer}>
      <summary>Provenance ({rows.length} fields from manifest.json)</summary>
      <dl className={`facts ${styles.wrapFacts}`}>
        {rows.map(([k, v]) => (
          <div key={k} style={{ display: "contents" }}>
            <dt>{k}</dt>
            <dd>
              <code>{v}</code>
            </dd>
          </div>
        ))}
      </dl>
      <Source paths={[src]} />
    </details>
  );
}

function Primary({ runId, metrics }: { runId: string; metrics: MetricsFile }) {
  const spec = primarySpec(metrics);
  const idx = indexMetrics(metrics);
  const src = runPath(runId, "metrics.json");
  const keys = ["tpr_at_fpr_0p05", "tpr_at_fpr_0p01", "roc_auc", "pr_auc", "base_rate"];
  return (
    <>
      <p className="hint">
        Predeclared primary: {metrics.primary.definition ?? "TPR at FPR ≤ 5% on same-topic different-author pairs"}.
        Slice <code>{spec.slice}</code>.{metrics.primary.note ? ` ${metrics.primary.note}` : ""}
      </p>
      <div className="table-wrap">
        <table className={styles.sticky}>
          <thead>
            <tr>
              <th scope="col">Comparator</th>
              {keys.map((k) => (
                <th scope="col" key={k}>
                  {label(k)}
                </th>
              ))}
              <th scope="col" className={styles.numCell}>
                Authors
              </th>
              <th scope="col" className={styles.numCell}>
                Pairs
              </th>
            </tr>
          </thead>
          <tbody>
            {comparators(metrics).map((c) => {
              const main = idx.get(`${c}|tpr_at_fpr_0p05|${spec.slice}`);
              const s = (i: number | undefined) => (i === undefined ? `${src} (no record)` : `${src} · records[${i}]`);
              return (
                <tr key={c} data-testid={`primary-${c}`}>
                  <th scope="row">{c}</th>
                  {keys.map((k) => {
                    const hit = idx.get(`${c}|${k}|${spec.slice}`);
                    return (
                      <td key={k} className={styles.nowrap}>
                        <MetricValue r={hit?.record} src={s(hit?.index)} />{" "}
                        {k !== "base_rate" && <Ci r={hit?.record} src={s(hit?.index)} />}
                      </td>
                    );
                  })}
                  <td className={styles.numCell}>
                    <Num text={count(main?.record.n_authors)} source={s(main?.index)} />
                  </td>
                  <td className={styles.numCell}>
                    <Num text={count(main?.record.n_pairs)} source={s(main?.index)} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <Source paths={[src]} />
    </>
  );
}

function SliceExplorer({ runId, metrics }: { runId: string; metrics: MetricsFile }) {
  const comps = comparators(metrics);
  const keys = metricKeys(metrics);
  const [comp, setComp] = useState(comps[0] ?? "");
  const [key, setKey] = useState(keys.includes("tpr_at_fpr_0p05") ? "tpr_at_fpr_0p05" : (keys[0] ?? ""));
  const idx = indexMetrics(metrics);
  const axes = sliceAxes(metrics);
  const src = runPath(runId, "metrics.json");
  return (
    <>
      <div className={styles.controls}>
        <label>
          Comparator
          <select value={comp} onChange={(e) => setComp(e.target.value)}>
            {comps.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label>
          Metric
          <select value={key} onChange={(e) => setKey(e.target.value)}>
            {keys.map((k) => (
              <option key={k} value={k}>
                {label(k)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="table-wrap">
        <table className={styles.sticky} data-testid="slice-table">
          <thead>
            <tr>
              <th scope="col">Size</th>
              {axes.neg.map((n) => (
                <th scope="col" key={n}>
                  {stratum(n === "all" ? "all" : n)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {axes.mps.map((m) => (
              <tr key={m}>
                <th scope="row">{mpsLabel(m)}</th>
                {axes.neg.map((n) => {
                  const hit = idx.get(`${comp}|${key}|mps=${m}|neg=${n}`);
                  const s = hit ? `${src} · records[${hit.index}]` : `${src} (no record)`;
                  return (
                    <td key={n} className={styles.nowrap}>
                      <MetricValue r={hit?.record} src={s} /> {key !== "base_rate" && <Ci r={hit?.record} src={s} />}
                      {hit && (
                        <span className={styles.sub}>
                          <Num text={count(hit.record.n_authors)} source={s} /> authors ·{" "}
                          <Num text={count(hit.record.n_pairs)} source={s} /> pairs
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">
        A cell with too few distinct negative authors is <em>unavailable</em> as the file records it (status
        &quot;insufficient&quot;), never 0.
      </p>
      <Source paths={[src]} />
    </>
  );
}

const PLOT = { x0: 24, x1: 194, y0: 10, y1: 180 };
const px = (x: number, xmax: number) => PLOT.x0 + (x / xmax) * (PLOT.x1 - PLOT.x0);
const py = (y: number) => PLOT.y1 - y * (PLOT.y1 - PLOT.y0);

function LineChart({
  curve,
  xmax,
  xLabel,
  yLabel,
  title,
  hline,
  ticks,
}: {
  curve: Curve;
  xmax: number;
  xLabel: string;
  yLabel: string;
  title: string;
  hline?: { y: number; text: string };
  ticks: number[];
}) {
  const clip = `clip-${title.replace(/[^a-z0-9]/gi, "")}`;
  const pts = curve.x.map((x, i) => `${px(x, xmax).toFixed(1)},${py(curve.y[i] ?? 0).toFixed(1)}`).join(" ");
  return (
    <svg className={styles.chart} viewBox="0 0 200 200" role="img" aria-label={title}>
      <defs>
        <clipPath id={clip}>
          <rect x={PLOT.x0} y={PLOT.y0 - 2} width={PLOT.x1 - PLOT.x0 + 2} height={PLOT.y1 - PLOT.y0 + 2} />
        </clipPath>
      </defs>
      {ticks.map((t) => (
        <g key={t}>
          <line className={styles.grid} x1={px(t, xmax)} x2={px(t, xmax)} y1={PLOT.y0} y2={PLOT.y1} />
          <text x={px(t, xmax)} y={PLOT.y1 + 8} textAnchor="middle">
            {xmax <= 0.1 ? `${+(t * 100).toFixed(1)}%` : t}
          </text>
        </g>
      ))}
      {[0, 0.5, 1].map((t) => (
        <text key={t} x={PLOT.x0 - 3} y={py(t) + 3} textAnchor="end">
          {t}
        </text>
      ))}
      <path className={styles.axis} d={`M${PLOT.x0} ${PLOT.y0} V${PLOT.y1} H${PLOT.x1}`} />
      {hline && (
        <>
          <line className={styles.base} x1={PLOT.x0} x2={PLOT.x1} y1={py(hline.y)} y2={py(hline.y)} />
          <text x={PLOT.x1} y={py(hline.y) - 2} textAnchor="end">
            {hline.text}
          </text>
        </>
      )}
      <polyline className={styles.curve} points={pts} clipPath={`url(#${clip})`} />
      <text x={(PLOT.x0 + PLOT.x1) / 2} y={198} textAnchor="middle">
        {xLabel}
      </text>
      <text x={6} y={95} textAnchor="middle" transform="rotate(-90 6 95)">
        {yLabel}
      </text>
    </svg>
  );
}

function Curves({ runId, metrics }: { runId: string; metrics: MetricsFile }) {
  const [file, setFile] = useState<CurvesFile | "loading" | string | null>(null);
  const [comp, setComp] = useState("");
  const [slice, setSlice] = useState("");
  const src = runPath(runId, "curves.json");
  const load = async () => {
    setFile("loading");
    try {
      const f = await research.runFile<CurvesFile>(runId, "curves.json");
      const spec = primarySpec(metrics);
      setComp(f.curves[0]?.comparator ?? "");
      setSlice(f.curves.some((c) => c.slice === spec.slice) ? spec.slice : (f.curves[0]?.slice ?? ""));
      setFile(f);
    } catch (e) {
      setFile(e instanceof Error ? e.message : "Could not load curves.json.");
    }
  };
  if (file === null)
    return (
      <button type="button" onClick={load}>
        Load ROC and precision–recall curves (curves.json can be tens of MB)
      </button>
    );
  if (file === "loading") return <Loading what="curves.json" />;
  if (typeof file === "string") return <p className="error" role="alert">{file}</p>;
  const slices = [...new Set(file.curves.map((c) => c.slice))];
  const comps = [...new Set(file.curves.map((c) => c.comparator))];
  const find = (kind: string) => {
    const i = file.curves.findIndex((c) => c.kind === kind && c.comparator === comp && c.slice === slice);
    return { i, c: file.curves[i] ?? null };
  };
  const roc = find("roc");
  const pr = find("pr");
  const base = indexMetrics(metrics).get(`${comp}|base_rate|${slice}`);
  const mSrc = runPath(runId, "metrics.json");
  const usable = (c: Curve | null): c is Curve => !!c && c.status === "ok" && c.x.length > 1;
  let body: ReactNode;
  if (!usable(roc.c) && !usable(pr.c)) body = <p>Curves for this slice: <Num text="unavailable" source={`${src} (no ok curve)`} /></p>;
  else
    body = (
      <>
        <div className={styles.charts}>
          {usable(roc.c) && (
            <figure className={styles.hist}>
              <LineChart
                curve={roc.c}
                xmax={0.05}
                ticks={[0, 0.01, 0.02, 0.03, 0.04, 0.05]}
                xLabel="False positive rate (0–5%)"
                yLabel="True positive rate"
                title={`ROC for ${comp} on ${slice}, zoomed to FPR 0 to 5%`}
              />
              <figcaption>ROC, zoomed to the 5% false-positive budget</figcaption>
            </figure>
          )}
          {usable(roc.c) && (
            <figure className={styles.hist}>
              <LineChart
                curve={roc.c}
                xmax={1}
                ticks={[0, 0.5, 1]}
                xLabel="False positive rate"
                yLabel="True positive rate"
                title={`Full ROC for ${comp} on ${slice}`}
              />
              <figcaption>ROC, full range</figcaption>
            </figure>
          )}
          {usable(pr.c) && (
            <figure className={styles.hist}>
              <LineChart
                curve={pr.c}
                xmax={1}
                ticks={[0, 0.5, 1]}
                xLabel="Recall"
                yLabel="Precision"
                title={`Precision–recall for ${comp} on ${slice}`}
                hline={isAvailable(base?.record) ? { y: base.record.value, text: `base rate ${fmt(base.record.value)}` } : undefined}
              />
              <figcaption>
                Precision–recall. Dashed: positive base rate{" "}
                <MetricValue r={base?.record} src={base ? `${mSrc} · records[${base.index}]` : `${mSrc} (no record)`} />, the
                precision of a random guess.
              </figcaption>
            </figure>
          )}
        </div>
        <p className="hint">
          {roc.c && (
            <>
              <Num text={count(roc.c.n_authors)} source={`${src} · curves[${roc.i}]`} /> authors,{" "}
              <Num text={count(roc.c.n_pairs)} source={`${src} · curves[${roc.i}]`} /> pairs. Oracle curves on the run&apos;s
              own pairs: not deployable thresholds.
            </>
          )}
        </p>
      </>
    );
  return (
    <>
      <div className={styles.controls}>
        <label>
          Comparator
          <select value={comp} onChange={(e) => setComp(e.target.value)}>
            {comps.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label>
          Slice
          <select value={slice} onChange={(e) => setSlice(e.target.value)}>
            {slices.map((s) => {
              const p = parseSlice(s);
              return (
                <option key={s} value={s}>
                  {mpsLabel(p.mps)} · {stratum(p.neg)}
                </option>
              );
            })}
          </select>
        </label>
      </div>
      {body}
      <Source paths={[src, mSrc]} />
    </>
  );
}

function Histograms({ runId }: { runId: string }) {
  const [h, setH] = useState<ScoreHistograms | "loading" | string | null>(null);
  const [comp, setComp] = useState("");
  const [mps, setMps] = useState("");
  const load = async () => {
    setH("loading");
    try {
      const r = await research.histograms(runId);
      setComp(Object.keys(r.edges)[0] ?? "");
      setMps(r.groups[0]?.messages_per_side ?? "");
      setH(r);
    } catch (e) {
      setH(e instanceof Error ? e.message : "Could not load score histograms.");
    }
  };
  const groups = useMemo(
    () => (h && typeof h === "object" ? h.groups.filter((g) => g.comparator === comp && g.messages_per_side === mps) : []),
    [h, comp, mps],
  );
  if (h === null)
    return (
      <button type="button" onClick={load}>
        Load score histograms (counted from predictions.parquet)
      </button>
    );
  if (h === "loading") return <Loading what="score histograms" />;
  if (typeof h === "string") return <p className="error" role="alert">Score histograms unavailable for this run. {h}</p>;
  const edges = h.edges[comp] ?? [];
  const sizes = [...new Set(h.groups.filter((g) => g.comparator === comp).map((g) => g.messages_per_side))];
  const src = h.source;
  const lo = edges[0];
  const hi = edges[edges.length - 1];
  return (
    <>
      <div className={styles.controls}>
        <label>
          Comparator
          <select
            value={comp}
            onChange={(e) => {
              setComp(e.target.value);
              const first = h.groups.find((g) => g.comparator === e.target.value);
              setMps(first?.messages_per_side ?? "");
            }}
          >
            {Object.keys(h.edges).map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
        </label>
        <label>
          Messages per side
          <select value={mps} onChange={(e) => setMps(e.target.value)}>
            {sizes.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
      </div>
      <p className="hint">
        Raw scores of {comp} ({h.score_semantics[comp] ?? "semantics not recorded"}): an uncalibrated similarity, not a
        probability. Same bins in every panel, from {fmt(lo)} to {fmt(hi)}; bar heights are scaled per panel. Positive
        (same-author) strata in accent, negative strata in grey.
      </p>
      <div className={styles.hists}>
        {groups.map((g) => {
          const max = Math.max(1, ...g.counts);
          const w = 180 / Math.max(1, g.counts.length);
          const s = `${src} (bin counts: ${comp}, ${g.messages_per_side} per side, ${g.stratum}, label ${g.label})`;
          return (
            <figure key={`${g.stratum}-${g.label}`} className={styles.hist} data-testid={`hist-${g.stratum}`}>
              <figcaption>
                {stratum(g.stratum)} · {g.label === 1 ? "same author" : "different authors"}
                <span className={styles.sub}>
                  <Num text={count(g.n_pairs)} source={s} /> pairs, <Num text={count(g.n_authors)} source={s} /> authors
                  {g.n_unscored > 0 && (
                    <>
                      , <Num text={count(g.n_unscored)} source={s} /> unscored
                    </>
                  )}
                </span>
              </figcaption>
              <svg viewBox="0 0 200 70" role="img" aria-label={`Score histogram, ${stratum(g.stratum)}, ${g.counts.join(" ")}`}>
                {g.counts.map((c, i) => (
                  <rect
                    key={i}
                    className={g.label === 1 ? styles.pos : styles.neg}
                    x={10 + i * w}
                    width={Math.max(0.5, w - 0.5)}
                    y={58 - (c / max) * 54}
                    height={(c / max) * 54}
                  >
                    <title>
                      {c} pairs in [{fmt(edges[i])}, {fmt(edges[i + 1])})
                    </title>
                  </rect>
                ))}
                <line className={styles.axis} x1={10} x2={190} y1={58} y2={58} />
                <text x={10} y={67}>
                  {fmt(lo, 2)}
                </text>
                <text x={190} y={67} textAnchor="end">
                  {fmt(hi, 2)}
                </text>
              </svg>
            </figure>
          );
        })}
      </div>
      <Source paths={[src]} />
    </>
  );
}

const DECISIONS = ["SUPPORTS", "INCONCLUSIVE", "INCONSISTENT"] as const;

function Fusion({ runId, fusion }: { runId: string; fusion: FusionFile }) {
  const src = runPath(runId, "fusion.json");
  const sizes = Object.entries(fusion.evaluation_half ?? {});
  const cal = fusion.calibration;
  return (
    <>
      <p className="hint">
        Deployable decisions on the evaluation half (thresholds fitted on the calibration half only). Calibration:{" "}
        {cal?.method ?? "method not recorded"}, population {cal?.population ?? "not recorded"},{" "}
        <Num text={count(cal?.n_cal_authors)} source={`${src} · calibration`} /> calibration authors.
      </p>
      <div className="table-wrap">
        <table className={styles.sticky}>
          <thead>
            <tr>
              <th scope="col">Size</th>
              <th scope="col" className={styles.numCell}>
                Authors
              </th>
              {DECISIONS.map((d) => (
                <th scope="col" key={`p${d}`} className={styles.numCell}>
                  Same author → {d}
                </th>
              ))}
              {DECISIONS.map((d) => (
                <th scope="col" key={`n${d}`} className={styles.numCell}>
                  Different → {d}
                </th>
              ))}
              <th scope="col" className={styles.numCell}>
                Cllr
              </th>
            </tr>
          </thead>
          <tbody>
            {sizes.map(([size, row]) => {
              const s = `${src} · evaluation_half.${size}`;
              return (
                <tr key={size}>
                  <th scope="row">{size === "all" ? "All sizes" : mpsLabel(size)}</th>
                  <td className={styles.numCell}>
                    <Num text={count(row.n_authors)} source={s} />
                  </td>
                  {DECISIONS.map((d) => (
                    <td key={`p${d}`} className={styles.numCell}>
                      <Num text={count(row[`pos_${d}`])} source={s} />
                    </td>
                  ))}
                  {DECISIONS.map((d) => (
                    <td key={`n${d}`} className={styles.numCell}>
                      <Num text={count(row[`neg_${d}`])} source={s} />
                    </td>
                  ))}
                  <td className={styles.numCell}>
                    <Num text={fmt(row.cllr)} source={s} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="hint">Counts of pairs as written in the file; reliability bins are not recorded in run artifacts.</p>
      <Source paths={[src]} />
    </>
  );
}

export function RunDashboard() {
  const runId = useSearchParams().get("id") ?? "";
  const [data, setData] = useState<RunData | string | null>(null);

  useEffect(() => {
    if (!runId) return;
    let live = true;
    setData(null);
    (async () => {
      const list = await research.listRuns();
      const entry = list.runs.find((r) => r.run_id === runId);
      if (!entry) throw new Error(`No committed run named ${runId}.`);
      const has = (f: string) => entry.files.includes(f);
      const [manifest, metrics, population, fusion] = await Promise.all([
        optional(has("manifest.json"), () => research.runFile<Json>(runId, "manifest.json")),
        optional(has("metrics.json"), () => research.runFile<MetricsFile>(runId, "metrics.json")),
        optional(has("eval_population.json"), () => research.runFile<Json>(runId, "eval_population.json")),
        optional(has("fusion.json"), () => research.runFile<FusionFile>(runId, "fusion.json")),
      ]);
      return { files: entry.files, manifest, metrics, population, fusion };
    })()
      .then((d) => live && setData(d))
      .catch((e: unknown) => live && setData(e instanceof Error ? e.message : "Could not load the run."));
    return () => {
      live = false;
    };
  }, [runId]);

  const back = (
    <p>
      <Link href="/research">← Run registry</Link>
    </p>
  );
  if (!runId)
    return (
      <>
        {back}
        <h1>Run dashboard</h1>
        <p>No run chosen. Pick one from the registry.</p>
      </>
    );
  if (data === null) return <Loading what={runId} />;
  if (typeof data === "string")
    return (
      <>
        {back}
        <h1>Run dashboard</h1>
        <p className="error" role="alert">{data}</p>
      </>
    );
  const popSrc = runPath(runId, "eval_population.json");
  const pop = data.population;
  return (
    <>
      {back}
      <h1>Run dashboard</h1>
      <p className={styles.runId}>{runId}</p>
      {(() => {
        const st = studyOf(runId);
        return st ? (
          <div className={styles.study}>
            <div className={styles.studyHead}>
              <span className={styles.code}>{st.code}</span>
              <h3>{st.title}</h3>
            </div>
            <p>{st.question}</p>
            <p className={styles.why}>{st.why}</p>
          </div>
        ) : null;
      })()}
      <dl className={`facts ${styles.wrapFacts}`}>
        <dt>Category</dt>
        <dd>{String(data.manifest?.run_category ?? "unavailable")}</dd>
        <dt>Dataset</dt>
        <dd>{String(data.manifest?.dataset_source ?? "unavailable")}</dd>
        <dt>Evaluated split</dt>
        <dd>{typeof pop?.split === "string" ? pop.split : "unavailable"}</dd>
        <dt>Distinct authors</dt>
        <dd>
          <Num text={count(pop?.n_distinct_authors as number | undefined)} source={popSrc} />
        </dd>
        <dt>Pairs</dt>
        <dd>
          <Num text={count(pop?.n_pairs as number | undefined)} source={popSrc} />
        </dd>
      </dl>
      <Provenance runId={runId} manifest={data.manifest} />

      {data.metrics ? (
        <>
          <Card id="primary-h" title="Primary metric and headline numbers">
            <Primary runId={runId} metrics={data.metrics} />
          </Card>
          <Card id="slices-h" title="Slice explorer">
            <SliceExplorer runId={runId} metrics={data.metrics} />
          </Card>
          {data.files.includes("curves.json") && (
            <Card id="curves-h" title="ROC and precision–recall">
              <Curves runId={runId} metrics={data.metrics} />
            </Card>
          )}
        </>
      ) : (
        <p className="hint">This run has no metrics.json: metrics unavailable.</p>
      )}
      <Card id="hist-h" title="Score histograms by stratum">
        <Histograms runId={runId} />
      </Card>
      {data.fusion && (
        <Card id="fusion-h" title="Fusion: deployable decisions">
          <Fusion runId={runId} fusion={data.fusion} />
        </Card>
      )}
    </>
  );
}
