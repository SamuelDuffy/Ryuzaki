"use client";

// W3-D model comparison. Two views:
//  ?cmp=<id>  a committed paired comparison: A − B differences with author-grouped paired
//             bootstrap CIs and the file's verdict (the only place a "better" claim comes from);
//  ?a=&b=     two runs side by side, after a compatibility check (same pair manifest?). No
//             difference is computed here: side-by-side values are not a paired comparison.
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import {
  STRATUM_LABELS,
  comparators,
  comparisonPath,
  count,
  indexMetrics,
  mpsLabel,
  parseSlice,
  primarySpec,
  research,
  runPath,
  type Compatibility,
  type ComparisonFile,
  type MetricsFile,
  type ResearchComparison,
} from "@/lib/research";
import { Card, Ci, Loading, MetricValue, Num, Source } from "../ui";
import styles from "../workbench.module.css";

const sliceLabel = (s: string) => {
  const p = parseSlice(s);
  return `${mpsLabel(p.mps)} · ${STRATUM_LABELS[p.neg] ?? p.neg.replaceAll("_", " ")}`;
};

const VERDICTS: Record<string, string> = {
  A_better: "A better (CI above 0)",
  B_better: "B better (CI below 0)",
  inconclusive: "No difference shown (CI includes 0)",
};

function PairedComparison({ id }: { id: string }) {
  const [file, setFile] = useState<ComparisonFile | string | null>(null);
  const [key, setKey] = useState("");
  useEffect(() => {
    let live = true;
    research
      .comparisonFile(id)
      .then((f) => {
        if (!live) return;
        setFile(f);
        const keys = [...new Set(f.results.map((r) => r.key ?? r.record.metric_id))];
        setKey(keys.find((k) => k.startsWith("tpr_at_fpr_0p05")) ?? keys[0] ?? "");
      })
      .catch((e: unknown) => live && setFile(e instanceof Error ? e.message : "Could not load the comparison."));
    return () => {
      live = false;
    };
  }, [id]);
  if (file === null) return <Loading what={id} />;
  if (typeof file === "string") return <p className="error" role="alert">{file}</p>;
  const src = comparisonPath(id);
  const keys = [...new Set(file.results.map((r) => r.key ?? r.record.metric_id))];
  const rows = file.results.map((r, i) => ({ r, i })).filter(({ r }) => (r.key ?? r.record.metric_id) === key);
  const inputs = Array.isArray(file.spec.inputs) ? (file.spec.inputs as Record<string, unknown>[]) : [];
  return (
    <Card id="paired-h" title={`Paired comparison ${id}`}>
      <p className="hint">
        Runs read:{" "}
        {inputs.map((inp, i) => (
          <span key={i} className={styles.runId}>
            {i > 0 && ", "}
            {typeof inp.run_id === "string" ? (
              <Link href={`/research/run?id=${encodeURIComponent(inp.run_id)}`}>{inp.run_id}</Link>
            ) : (
              "unknown run"
            )}
          </span>
        ))}
        . Differences are A − B on the same pairs, with author-grouped paired bootstrap intervals (rule 8: the simpler
        model stays unless the other wins beyond its CI).
      </p>
      <div className={styles.controls}>
        <label>
          Metric
          <select value={key} onChange={(e) => setKey(e.target.value)}>
            {keys.map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
      </div>
      <div className="table-wrap">
        <table className={styles.sticky} data-testid="paired-table">
          <thead>
            <tr>
              <th scope="col">A − B</th>
              <th scope="col">Slice</th>
              <th scope="col">Difference [95% CI]</th>
              <th scope="col">Verdict in file</th>
              <th scope="col" className={styles.numCell}>
                Authors
              </th>
              <th scope="col" className={styles.numCell}>
                Pairs
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map(({ r, i }) => {
              const s = `${src} · results[${i}]`;
              return (
                <tr key={i}>
                  <th scope="row" className={styles.nowrap}>
                    {r.a ?? "A"} − {r.b ?? "B"}
                  </th>
                  <td>{r.record.slice ? sliceLabel(r.record.slice) : "unavailable"}</td>
                  <td className={styles.nowrap}>
                    <MetricValue r={r.record} src={s} /> <Ci r={r.record} src={s} />
                  </td>
                  <td>{r.verdict ? (VERDICTS[r.verdict] ?? r.verdict) : "not recorded"}</td>
                  <td className={styles.numCell}>
                    <Num text={count(r.record.n_authors)} source={s} />
                  </td>
                  <td className={styles.numCell}>
                    <Num text={count(r.record.n_pairs)} source={s} />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <Source paths={[src]} />
    </Card>
  );
}

type SideBySide = { compat: Compatibility; metrics: [MetricsFile | null, MetricsFile | null]; related: ResearchComparison[] };

function RunPair({ a, b }: { a: string; b: string }) {
  const [data, setData] = useState<SideBySide | string | null>(null);
  useEffect(() => {
    let live = true;
    (async () => {
      const [compat, runs, cmps] = await Promise.all([
        research.compatibility(a, b),
        research.listRuns(),
        research.listComparisons(),
      ]);
      const load = (id: string) =>
        runs.runs.find((r) => r.run_id === id)?.files.includes("metrics.json")
          ? research.runFile<MetricsFile>(id, "metrics.json")
          : Promise.resolve(null);
      const metrics = (await Promise.all([load(a), load(b)])) as [MetricsFile | null, MetricsFile | null];
      const related = cmps.comparisons.filter((c) => (c.run_ids ?? []).some((r) => r === a || r === b));
      return { compat, metrics, related };
    })()
      .then((d) => live && setData(d))
      .catch((e: unknown) => live && setData(e instanceof Error ? e.message : "Could not load the runs."));
    return () => {
      live = false;
    };
  }, [a, b]);
  const comps = useMemo(() => {
    if (!data || typeof data === "string") return [];
    return [...new Set(data.metrics.flatMap((m) => (m ? comparators(m) : [])))];
  }, [data]);
  if (data === null) return <Loading what="the two runs" />;
  if (typeof data === "string") return <p className="error" role="alert">{data}</p>;
  const { compat } = data;
  return (
    <>
      <Card id="compat-h" title="Can these runs be compared?">
        <p data-testid="compat-verdict" className={compat.compatible ? undefined : styles.warn}>
          {compat.compatible
            ? "Yes: same pair manifest, split manifest, dataset and evaluated split. Values are on the same pairs, but a difference still needs a paired bootstrap to be claimed."
            : "No: the runs did not score the same pairs. Do not read the gap between their numbers as one model beating the other."}
        </p>
        {compat.warnings.length > 0 && (
          <ul>
            {compat.warnings.map((w) => (
              <li key={w} className={styles.warn}>
                {w}
              </li>
            ))}
          </ul>
        )}
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Field</th>
                <th scope="col">Run A</th>
                <th scope="col">Run B</th>
                <th scope="col">Same?</th>
              </tr>
            </thead>
            <tbody>
              {compat.checks.map((c) => (
                <tr key={c.field}>
                  <th scope="row">{c.field}</th>
                  <td className={styles.runId}>{c.a ?? "not recorded"}</td>
                  <td className={styles.runId}>{c.b ?? "not recorded"}</td>
                  <td>{c.same ? "yes" : "no"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <Source paths={[runPath(a, "manifest.json"), runPath(b, "manifest.json")]} />
      </Card>
      <Card id="side-h" title="Primary metric side by side">
        <div className="table-wrap">
          <table className={styles.sticky}>
            <thead>
              <tr>
                <th scope="col">Comparator</th>
                {[a, b].map((id, k) => (
                  <th scope="col" key={id} className={styles.runId}>
                    {k === 0 ? "A" : "B"}: <Link href={`/research/run?id=${encodeURIComponent(id)}`}>{id}</Link>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {comps.map((c) => (
                <tr key={c}>
                  <th scope="row">{c}</th>
                  {[a, b].map((id, k) => {
                    const m = data.metrics[k];
                    const src = runPath(id, "metrics.json");
                    if (!m) return <td key={id}><Num text="unavailable" source={`${src} (no file)`} /></td>;
                    const spec = primarySpec(m);
                    const hit = indexMetrics(m).get(`${c}|tpr_at_fpr_0p05|${spec.slice}`);
                    const s = hit ? `${src} · records[${hit.index}]` : `${src} (no record for ${c})`;
                    return (
                      <td key={id} className={styles.nowrap}>
                        <MetricValue r={hit?.record} src={s} /> <Ci r={hit?.record} src={s} />
                        {hit && (
                          <span className={styles.sub}>
                            <Num text={count(hit.record.n_authors)} source={s} /> authors · {spec.slice}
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
          TPR at FPR ≤ 5% on each run&apos;s predeclared primary slice. No difference is computed on this page.
        </p>
      </Card>
      <Card id="related-h" title="Committed paired comparisons that read these runs">
        {data.related.length === 0 ? (
          <p>None. A model claim needs one (paired author-grouped bootstrap on the same pairs).</p>
        ) : (
          <ul>
            {data.related.map((c) => (
              <li key={c.comparison_id}>
                <Link href={`/research/compare?cmp=${encodeURIComponent(c.comparison_id)}`}>{c.comparison_id}</Link>{" "}
                <span className="hint">({(c.run_ids ?? []).join(", ")})</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}

export function Compare() {
  const q = useSearchParams();
  const cmp = q.get("cmp");
  const a = q.get("a");
  const b = q.get("b");
  return (
    <>
      <p>
        <Link href="/research">← Run registry</Link>
      </p>
      <h1>Compare</h1>
      {cmp ? (
        <PairedComparison id={cmp} />
      ) : a && b ? (
        <RunPair a={a} b={b} />
      ) : (
        <p>Tick two runs in the registry, or open a paired comparison.</p>
      )}
    </>
  );
}
