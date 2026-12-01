"use client";

import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  DESCRIPTOR_LABELS,
  STRATUM_LABELS,
  analysisPath,
  comparators,
  count,
  fmt,
  indexMetrics,
  indexSlices,
  isAvailable,
  isSummary,
  metricKeys,
  mpsLabel,
  primarySpec,
  research,
  runPath,
  sliceAxes,
  type Curve,
  type CurvesFile,
  type DescriptorSummary,
  type FailureReport,
  type MetricRecord,
  type MetricsFile,
  type ResearchAnalysis,
  type ResearchRun,
  type SlicesFile,
} from "@/lib/research";
import styles from "./errors.module.css";

type Manifest = Record<string, unknown>;

/** A number from a committed file. The tooltip names the file (and record) it came from. */
function Num({ text, source }: { text: string; source: string }) {
  const missing = text === "unavailable";
  return (
    <span className={missing ? styles.unavailable : styles.num} title={`Source: ${source}`} data-source={source}>
      {text}
    </span>
  );
}

function Source({ paths }: { paths: string[] }) {
  return (
    <p className={styles.source}>
      Source{paths.length > 1 ? "s" : ""}:{" "}
      {paths.map((p, i) => (
        <span key={p}>
          {i > 0 && ", "}
          <code>{p}</code>
        </span>
      ))}
    </p>
  );
}

function MetricValue({ r, src }: { r: MetricRecord | undefined; src: string }) {
  if (!isAvailable(r)) {
    const why = r ? (r.warnings.length ? r.warnings.join("; ") : r.result_status) : "no record";
    return <Num text="unavailable" source={`${src} (${why})`} />;
  }
  return <Num text={fmt(r.value)} source={src} />;
}

function Ci({ r, src }: { r: MetricRecord | undefined; src: string }) {
  // No value means no interval either; the value cell already says "unavailable".
  if (!isAvailable(r)) return null;
  if (r.ci_lower === null || r.ci_upper === null) {
    return (
      <span className={styles.ci}>
        CI <Num text="unavailable" source={src} />
      </span>
    );
  }
  return (
    <span className={styles.ci}>
      [<Num text={fmt(r.ci_lower)} source={src} />, <Num text={fmt(r.ci_upper)} source={src} />]
    </span>
  );
}

const METRIC_LABELS: Record<string, string> = {
  tpr_at_fpr_0p05: "TPR at FPR ≤ 5%",
  tpr_at_fpr_0p01: "TPR at FPR ≤ 1% (exploratory)",
  roc_auc: "ROC-AUC",
  pr_auc: "PR-AUC",
  eer: "Equal error rate",
  base_rate: "Positive base rate",
};

function PrimaryCard({ runId, metrics }: { runId: string; metrics: MetricsFile }) {
  const src = runPath(runId, "metrics.json");
  const spec = primarySpec(metrics);
  const idx = indexMetrics(metrics);
  const rows = comparators(metrics);
  const keys = [spec.prefix, "tpr_at_fpr_0p01"];
  return (
    <section className="card" aria-labelledby="primary-h">
      <h2 id="primary-h">Primary metric</h2>
      <p className="hint">
        {metrics.primary?.definition ?? "TPR at FPR ≤ 5% on same-topic different-author pairs (predeclared, CLAUDE.md)."}{" "}
        Slice <code>{spec.slice}</code>. Sample sizes are distinct authors first, then pairs.
      </p>
      {metrics.primary?.note && <p className="hint">Run note: {metrics.primary.note}</p>}
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Comparator</th>
              <th scope="col">Metric</th>
              <th scope="col">Value</th>
              <th scope="col">CI</th>
              <th scope="col">Authors</th>
              <th scope="col">Pairs</th>
              <th scope="col">Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.flatMap((c) =>
              keys.map((k) => {
                const hit = idx.get(`${c}|${k}|${spec.slice}`);
                const r = hit?.record;
                const s = hit ? `${src} · records[${hit.index}]` : src;
                return (
                  <tr key={`${c}-${k}`} data-testid={`primary-${c}-${k}`}>
                    <th scope="row">{c}</th>
                    <td>{METRIC_LABELS[k] ?? k}</td>
                    <td className={styles.numCell}>
                      <MetricValue r={r} src={s} />
                    </td>
                    <td>
                      <Ci r={r} src={s} />
                    </td>
                    <td className={styles.numCell}>
                      <Num text={count(r?.n_authors)} source={s} />
                    </td>
                    <td className={styles.numCell}>
                      <Num text={count(r?.n_pairs)} source={s} />
                    </td>
                    <td>{r ? r.result_status : "no record"}</td>
                  </tr>
                );
              }),
            )}
          </tbody>
        </table>
      </div>
      {(() => {
        const first = rows.map((c) => idx.get(`${c}|${spec.prefix}|${spec.slice}`)?.record).find(Boolean);
        return first ? (
          <p className="hint">
            Score semantics: <code>{first.score_semantics}</code>. Threshold: {first.threshold_source ?? "none recorded"}.
            {first.estimation_method && <> CI: {first.estimation_method}.</>}
          </p>
        ) : null;
      })()}
      <Source paths={[src]} />
    </section>
  );
}

function SliceCard({ runId, metrics, slices }: { runId: string; metrics: MetricsFile; slices: SlicesFile | null }) {
  const comps = comparators(metrics);
  const keys = metricKeys(metrics).filter((k) => k !== "base_rate");
  const [comp, setComp] = useState(comps[0] ?? "");
  const [key, setKey] = useState(keys.includes("tpr_at_fpr_0p05") ? "tpr_at_fpr_0p05" : (keys[0] ?? ""));
  const c = comps.includes(comp) ? comp : (comps[0] ?? "");
  const idx = useMemo(() => indexMetrics(metrics), [metrics]);
  const sIdx = useMemo(() => (slices ? indexSlices(slices) : null), [slices]);
  const axes = useMemo(() => sliceAxes(metrics), [metrics]);
  const mSrc = runPath(runId, "metrics.json");
  const sSrc = runPath(runId, "slices.json");
  return (
    <section className="card" aria-labelledby="slices-h">
      <h2 id="slices-h">Slices: negative stratum × messages per side</h2>
      <p className="hint">
        Each cell: the metric with its author-grouped CI, then distinct authors and negative pairs in that slice. A slice
        the run could not measure says “unavailable” (hover for the reason).
      </p>
      <div className={styles.controls}>
        <label>
          Comparator
          <select value={c} onChange={(e) => setComp(e.target.value)}>
            {comps.map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </label>
        <label>
          Metric
          <select value={key} onChange={(e) => setKey(e.target.value)}>
            {keys.map((k) => (
              <option key={k} value={k}>
                {METRIC_LABELS[k] ?? k}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="table-wrap">
        <table className={styles.sliceTable} data-testid="slice-table">
          <thead>
            <tr>
              <th scope="col">Messages per side</th>
              {axes.neg.map((n) => (
                <th scope="col" key={n}>
                  {STRATUM_LABELS[n] ?? n}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {axes.mps.map((m) => (
              <tr key={m}>
                <th scope="row">{mpsLabel(m)}</th>
                {axes.neg.map((n) => {
                  const slice = `mps=${m}|neg=${n}`;
                  const hit = idx.get(`${c}|${key}|${slice}`);
                  const s = hit ? `${mSrc} · records[${hit.index}]` : mSrc;
                  const row = sIdx?.get(`${c}|${slice}`);
                  const rs = row ? `${sSrc} · slices[${row.index}]` : sSrc;
                  return (
                    <td key={n}>
                      <MetricValue r={hit?.record} src={s} /> <Ci r={hit?.record} src={s} />
                      <span className={styles.sub}>
                        <Num text={count(row?.row.n_authors)} source={rs} /> authors ·{" "}
                        <Num text={count(row?.row.n_negative)} source={rs} /> neg
                      </span>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Source paths={slices ? [mSrc, sSrc] : [mSrc]} />
    </section>
  );
}

function RocCard({ runId, metrics }: { runId: string; metrics: MetricsFile }) {
  const spec = primarySpec(metrics);
  const comp = comparators(metrics)[0] ?? "";
  const [state, setState] = useState<{ curve: Curve | null; index: number } | "loading" | string | null>(null);
  const src = runPath(runId, "curves.json");
  const load = async () => {
    setState("loading");
    try {
      const f = await research.runFile<CurvesFile>(runId, "curves.json");
      const index = f.curves.findIndex((c) => c.kind === "roc" && c.comparator === comp && c.slice === spec.slice);
      setState({ curve: index >= 0 ? f.curves[index] : null, index });
    } catch (e) {
      setState(e instanceof Error ? e.message : "Could not load curves.json.");
    }
  };
  let body: ReactNode = null;
  if (state === "loading") body = <p role="status">Loading curves.json…</p>;
  else if (typeof state === "string") body = <p className="error">{state}</p>;
  else if (state) {
    const { curve, index } = state;
    const s = `${src} · curves[${index}]`;
    if (!curve || curve.status !== "ok" || curve.x.length < 2) {
      body = (
        <p>
          ROC for this slice: <Num text="unavailable" source={`${s} (${curve ? curve.status : "no curve"})`} />
        </p>
      );
    } else {
      const pts = curve.x.map((x, i) => `${(20 + x * 170).toFixed(1)},${(180 - curve.y[i] * 170).toFixed(1)}`).join(" ");
      body = (
        <>
          <svg className={styles.roc} viewBox="0 0 200 200" role="img" aria-label={`ROC curve for ${comp} on ${spec.slice}`}>
            <path className={styles.axis} d="M20 10 V180 H190" />
            <line className={styles.budget} x1={20 + 0.05 * 170} x2={20 + 0.05 * 170} y1={10} y2={180} />
            <polyline className={styles.curve} points={pts} />
            <text x={105} y={196} textAnchor="middle">
              False positive rate
            </text>
            <text x={6} y={95} textAnchor="middle" transform="rotate(-90 6 95)">
              True positive rate
            </text>
            <text x={20 + 0.05 * 170 + 2} y={18}>
              FPR 5%
            </text>
          </svg>
          <p className="hint">
            <Num text={count(curve.n_authors)} source={s} /> authors, <Num text={count(curve.n_pairs)} source={s} /> pairs.
            Dashed line: the 5% false-positive budget.
          </p>
        </>
      );
    }
  }
  return (
    <section className="card" aria-labelledby="roc-h">
      <h2 id="roc-h">ROC curve (primary slice, comparator {comp})</h2>
      <p className="hint">curves.json can be tens of megabytes, so it loads only when asked.</p>
      <div className="button-row">
        <button type="button" onClick={load} disabled={state === "loading"}>
          Load ROC curve
        </button>
      </div>
      {body}
      <Source paths={[src]} />
    </section>
  );
}

const DECISIONS = ["SUPPORTS", "INCONCLUSIVE", "INCONSISTENT"];
const condLabel = (c: string) => {
  const [k, q] = c.split("x");
  return q ? `${k} known × ${q} questioned` : c;
};
const digitsFor = (d: string) => (/tokens|habits|days/.test(d) ? 1 : 3);

function Summ({ s, d, src }: { s: DescriptorSummary | undefined; d: string; src: string }) {
  const v = s?.[d];
  if (!isSummary(v)) return <Num text="unavailable" source={src} />;
  return (
    <>
      <Num text={fmt(v.median, digitsFor(d))} source={src} />{" "}
      <span className={styles.ci}>
        (q75 <Num text={fmt(v.q75, digitsFor(d))} source={src} />)
      </span>
    </>
  );
}

function FailureFindings({
  analysis,
  report,
  runIds,
  onOpenRun,
}: {
  analysis: string;
  report: FailureReport;
  runIds: Set<string>;
  onOpenRun: (id: string) => void;
}) {
  const src = analysisPath(analysis, "report.json");
  const fs = report.false_supports ?? {};
  const fi = report.false_inconsistent ?? {};
  const decisions = report.decisions ?? {};
  const conditions = [...new Set([...Object.keys(fs.by_condition ?? {}), ...Object.keys(fi.by_condition ?? {})])].sort();
  const strata = [...new Set([...Object.keys(fs.stratum_base ?? {}), ...Object.keys(fs.by_stratum ?? {})])];
  const descriptors = Object.keys(DESCRIPTOR_LABELS);
  const ref = report.reference_run;
  return (
    <section className={`card ${styles.findings}`} aria-labelledby={`f-${analysis}`} data-testid={`failures-${analysis}`}>
      <h2 id={`f-${analysis}`}>Failure analysis: {report.register ?? analysis}</h2>
      <dl className={`facts ${styles.wrapFacts}`}>
        <div className="fact">
          <dt>Split</dt>
          <dd>{report.split ?? "unavailable"}</dd>
        </div>
        <div className="fact">
          <dt>Deployed profile</dt>
          <dd>
            <code>{report.profile ?? "unavailable"}</code>
          </dd>
        </div>
        <div className="fact">
          <dt>Reference run</dt>
          <dd>
            {ref ? (
              runIds.has(ref) ? (
                <button type="button" className="button-link" onClick={() => onOpenRun(ref)}>
                  Open {ref}
                </button>
              ) : (
                <code>{ref}</code>
              )
            ) : (
              "unavailable"
            )}
          </dd>
        </div>
      </dl>

      <h3>Deployed decisions by true label</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">True label</th>
              {DECISIONS.map((d) => (
                <th scope="col" key={d}>
                  {d}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(decisions).map(([label, row]) => (
              <tr key={label}>
                <th scope="row">{label.replace("_", " ")}</th>
                {DECISIONS.map((d) => (
                  <td key={d} className={styles.numCell}>
                    <Num text={count(row[d])} source={`${src} · decisions.${label}.${d}`} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3>False SUPPORTS (different authors matched)</h3>
      <dl className={`facts ${styles.wrapFacts}`}>
        <div className="fact">
          <dt>Error pairs</dt>
          <dd>
            <Num text={count(fs.errors?.n_pairs as number | undefined)} source={`${src} · false_supports.errors.n_pairs`} /> pairs,{" "}
            <Num text={count(fs.errors?.n_authors as number | undefined)} source={`${src} · false_supports.errors.n_authors`} />{" "}
            authors, <Num text={count(fs.distinct_author_pairs)} source={`${src} · false_supports.distinct_author_pairs`} />{" "}
            distinct author pairs
          </dd>
        </div>
        <div className="fact">
          <dt>Most errors involving one author</dt>
          <dd>
            <Num text={count(fs.most_frequent_author_count)} source={`${src} · false_supports.most_frequent_author_count`} />
          </dd>
        </div>
      </dl>
      {strata.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Negative stratum</th>
                <th scope="col">False SUPPORTS</th>
                <th scope="col">Negatives in stratum</th>
              </tr>
            </thead>
            <tbody>
              {strata.map((s) => (
                <tr key={s}>
                  <th scope="row">{STRATUM_LABELS[s] ?? s}</th>
                  <td className={styles.numCell}>
                    <Num text={count(fs.by_stratum?.[s] ?? 0)} source={`${src} · false_supports.by_stratum.${s} (absent = 0)`} />
                  </td>
                  <td className={styles.numCell}>
                    <Num text={count(fs.stratum_base?.[s])} source={`${src} · false_supports.stratum_base.${s}`} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <h3>False INCONSISTENT (true author excluded)</h3>
      <p>
        <Num text={count(fi.errors?.n_pairs as number | undefined)} source={`${src} · false_inconsistent.errors.n_pairs`} /> pairs,{" "}
        <Num text={count(fi.errors?.n_authors as number | undefined)} source={`${src} · false_inconsistent.errors.n_authors`} />{" "}
        authors.
      </p>

      <h3>Errors by size condition</h3>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Condition</th>
              <th scope="col">False SUPPORTS</th>
              <th scope="col">False INCONSISTENT</th>
            </tr>
          </thead>
          <tbody>
            {conditions.map((c) => (
              <tr key={c}>
                <th scope="row">{condLabel(c)}</th>
                <td className={styles.numCell}>
                  <Num text={count(fs.by_condition?.[c] ?? 0)} source={`${src} · false_supports.by_condition.${c} (absent = 0)`} />
                </td>
                <td className={styles.numCell}>
                  <Num
                    text={count(fi.by_condition?.[c] ?? 0)}
                    source={`${src} · false_inconsistent.by_condition.${c} (absent = 0)`}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <h3>What the errors look like (median, q75)</h3>
      <p className="hint">Errors against correctly decided pairs of the same true label. Counts and medians only; no text.</p>
      <div className="table-wrap">
        <table data-testid="descriptor-table">
          <thead>
            <tr>
              <th scope="col">Descriptor</th>
              <th scope="col">False SUPPORTS</th>
              <th scope="col">Correct negatives</th>
              <th scope="col">False INCONSISTENT</th>
              <th scope="col">Correct positives</th>
              <th scope="col">Spearman with LR (negatives)</th>
            </tr>
          </thead>
          <tbody>
            {descriptors.map((d) => (
              <tr key={d}>
                <th scope="row">{DESCRIPTOR_LABELS[d]}</th>
                <td>
                  <Summ s={fs.errors} d={d} src={`${src} · false_supports.errors.${d}`} />
                </td>
                <td>
                  <Summ s={fs.correct_negatives} d={d} src={`${src} · false_supports.correct_negatives.${d}`} />
                </td>
                <td>
                  <Summ s={fi.errors} d={d} src={`${src} · false_inconsistent.errors.${d}`} />
                </td>
                <td>
                  <Summ s={fi.correct_positives} d={d} src={`${src} · false_inconsistent.correct_positives.${d}`} />
                </td>
                <td className={styles.numCell}>
                  <Num
                    text={fmt(report.spearman_llr_vs_descriptor_negatives?.[d])}
                    source={`${src} · spearman_llr_vs_descriptor_negatives.${d}`}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="hint">
        The written investigation is <code>docs/failure_analysis.md</code>; numbers on this page come from the file below.
      </p>
      <Source paths={[src]} />
    </section>
  );
}

const isFailureAnalysis = (a: ResearchAnalysis) => a.analysis_id.startsWith("w3e_failures-") && a.files.includes("report.json");

export function ErrorExplorer() {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const [runs, setRuns] = useState<ResearchRun[] | null>(null);
  const [failures, setFailures] = useState<{ id: string; report: FailureReport }[]>([]);
  const [listError, setListError] = useState<string | null>(null);
  const [runId, setRunId] = useState<string | null>(params.get("run"));
  const [data, setData] = useState<{
    runId: string;
    metrics: MetricsFile | null;
    slices: SlicesFile | null;
    manifest: Manifest | null;
    error?: string;
  } | null>(null);

  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const [r, a] = await Promise.all([research.listRuns(), research.listAnalyses()]);
        const reports = await Promise.all(
          a.analyses.filter(isFailureAnalysis).map(async (x) => ({
            id: x.analysis_id,
            report: await research.analysisFile<FailureReport>(x.analysis_id, "report.json"),
          })),
        );
        if (!live) return;
        setRuns(r.runs);
        setFailures(reports);
        setRunId((cur) => {
          if (cur && r.runs.some((x) => x.run_id === cur)) return cur;
          const ref = reports.map((x) => x.report.reference_run).find((id) => r.runs.some((x) => x.run_id === id));
          return ref ?? r.runs.find((x) => x.files.includes("metrics.json"))?.run_id ?? null;
        });
      } catch (e) {
        if (live) setListError(e instanceof Error ? e.message : "Could not list artifacts.");
      }
    })();
    return () => {
      live = false;
    };
  }, []);

  const run = runs?.find((r) => r.run_id === runId) ?? null;

  useEffect(() => {
    if (!run) return;
    let live = true;
    const get = <T,>(f: string) => (run.files.includes(f) ? research.runFile<T>(run.run_id, f) : Promise.resolve(null));
    Promise.all([get<MetricsFile>("metrics.json"), get<SlicesFile>("slices.json"), get<Manifest>("manifest.json")])
      .then(([metrics, slices, manifest]) => live && setData({ runId: run.run_id, metrics, slices, manifest }))
      .catch(
        (e: unknown) =>
          live &&
          setData({
            runId: run.run_id,
            metrics: null,
            slices: null,
            manifest: null,
            error: e instanceof Error ? e.message : "Could not load the run.",
          }),
      );
    return () => {
      live = false;
    };
  }, [run]);

  const choose = useCallback(
    (id: string) => {
      setRunId(id);
      router.replace(`${pathname}?run=${encodeURIComponent(id)}`, { scroll: false });
    },
    [router, pathname],
  );

  const runIds = useMemo(() => new Set((runs ?? []).map((r) => r.run_id)), [runs]);
  const current = data && run && data.runId === run.run_id ? data : null;
  const str = (k: string) => {
    const v = current?.manifest?.[k];
    return typeof v === "string" ? v : "unavailable";
  };

  return (
    <>
      <h1>Error explorer</h1>
      <p>
        Research view of committed validation artifacts: metrics, slices and the W3-E failure analysis. These are
        population results for the method, not evidence about any case. Every number names the file it came from (hover
        it, or see the source line under each panel).
      </p>
      {listError && (
        <p className="error" role="alert">
          {listError}
        </p>
      )}
      {!runs && !listError && <p role="status">Loading artifact list…</p>}
      {runs && (
        <section className="card" aria-labelledby="run-h">
          <h2 id="run-h">Run</h2>
          {runs.length === 0 ? (
            <p>No runs under artifacts/runs.</p>
          ) : (
            <div className={styles.controls}>
              <label>
                Run (artifacts/runs/…)
                <select value={runId ?? ""} onChange={(e) => choose(e.target.value)}>
                  {runs.map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.run_id}
                      {r.run_category ? ` · ${r.run_category}` : ""}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}
          {run && current && (
            <dl className={`facts ${styles.wrapFacts}`}>
              <div className="fact">
                <dt>Category</dt>
                <dd>{str("run_category")}</dd>
              </div>
              <div className="fact">
                <dt>Dataset</dt>
                <dd>{str("dataset_source")}</dd>
              </div>
              <div className="fact">
                <dt>Calibration population</dt>
                <dd>{str("calibration_population")}</dd>
              </div>
              <div className="fact">
                <dt>Generated</dt>
                <dd>{str("generated_at_utc")}</dd>
              </div>
              <div className="fact">
                <dt>Files</dt>
                <dd>{run.files.join(", ") || "none"}</dd>
              </div>
            </dl>
          )}
          {run && <Source paths={[runPath(run.run_id, "manifest.json")]} />}
        </section>
      )}
      {current?.error && (
        <p className="error" role="alert">
          {current.error}
        </p>
      )}
      {run && !current && <p role="status">Loading run…</p>}
      {current && run && !current.metrics && !current.error && (
        <p className="card">This run has no metrics.json: primary metric and slices are unavailable.</p>
      )}
      {current?.metrics && run && (
        <>
          <PrimaryCard runId={run.run_id} metrics={current.metrics} />
          <SliceCard key={run.run_id} runId={run.run_id} metrics={current.metrics} slices={current.slices} />
          {run.files.includes("curves.json") && (
            <RocCard key={`roc-${run.run_id}`} runId={run.run_id} metrics={current.metrics} />
          )}
        </>
      )}
      {runs &&
        (failures.length === 0 ? (
          <p className="card">No W3-E failure analysis artifact (artifacts/analyses/w3e_failures-*) is committed.</p>
        ) : (
          failures.map((f) => (
            <FailureFindings key={f.id} analysis={f.id} report={f.report} runIds={runIds} onOpenRun={choose} />
          ))
        ))}
    </>
  );
}
