"use client";

// W3-D research workbench, home: the run registry and the committed paired comparisons.
// Read-only. Sizes come from each run's eval_population.json; provenance from manifest.json.
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  count,
  research,
  runPath,
  type ResearchComparison,
  type ResearchRun,
} from "@/lib/research";
import {
  COMPARATORS,
  GROUPS,
  NAME_KEY,
  STUDIES,
  studyOf,
} from "@/lib/researchCatalog";
import { FINDINGS } from "@/lib/researchFindings";
import { Finding } from "./Finding";
import { Card, Loading, Num, Source } from "./ui";
import styles from "./workbench.module.css";

type Loaded = {
  runs: ResearchRun[];
  comparisons: ResearchComparison[];
  analyses: string[];
};

const uniq = (xs: (string | null | undefined)[]) =>
  [...new Set(xs.filter((x): x is string => typeof x === "string"))].sort();

export function Workbench() {
  const router = useRouter();
  const [data, setData] = useState<Loaded | string | null>(null);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [dataset, setDataset] = useState("");
  const [split, setSplit] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [study, setStudy] = useState("");

  useEffect(() => {
    let live = true;
    Promise.all([
      research.listRuns(),
      research.listComparisons(),
      research.listAnalyses(),
    ])
      .then(
        ([r, c, a]) =>
          live &&
          setData({
            runs: r.runs,
            comparisons: c.comparisons,
            analyses: a.analyses.map((x) => x.analysis_id),
          }),
      )
      .catch(
        (e: unknown) =>
          live &&
          setData(
            e instanceof Error ? e.message : "Could not load the registry.",
          ),
      );
    return () => {
      live = false;
    };
  }, []);

  const runs = useMemo(() => {
    if (!data || typeof data === "string") return [];
    const q = query.trim().toLowerCase();
    return data.runs.filter(
      (r) =>
        (!q ||
          r.run_id.toLowerCase().includes(q) ||
          (r.experiment_id ?? "").toLowerCase().includes(q) ||
          (studyOf(r.run_id)?.title ?? "").toLowerCase().includes(q)) &&
        (!category || r.run_category === category) &&
        (!dataset || r.dataset_source === dataset) &&
        (!split || r.split === split) &&
        (!study || studyOf(r.run_id)?.code === study),
    );
  }, [data, query, category, dataset, split, study]);

  if (data === null) return <Loading what="the run registry" />;
  if (typeof data === "string")
    return (
      <p className="error" role="alert">
        {data}
      </p>
    );

  const toggle = (id: string) =>
    setPicked((p) =>
      p.includes(id) ? p.filter((x) => x !== id) : [...p, id].slice(-2),
    );

  return (
    <>
      <h1>Research workbench</h1>
      <p className={styles.lede}>
        Every experiment run while building Ryuzaki. Each study below asked one
        question; its runs hold the measured numbers, which open from the table
        further down. Nothing here is case data.
      </p>

      <Card id="studies-h" title="Studies">
        {GROUPS.map(([g, title, blurb]) => (
          <section key={g} className={styles.group}>
            <h3 className={styles.groupH}>{title}</h3>
            <p className={styles.groupP}>{blurb}</p>
            <ul className={styles.studies}>
              {STUDIES.filter((st) => st.group === g).map((st) => {
                const n = data.runs.filter(
                  (r) => studyOf(r.run_id)?.code === st.code,
                ).length;
                const nA = data.analyses.filter(
                  (id) => studyOf(id)?.code === st.code,
                ).length;
                if (!n && !nA) return null;
                const found = FINDINGS[st.code];
                return (
                  <li key={st.code} className={styles.study}>
                    <div className={styles.studyHead}>
                      <span className={styles.code}>{st.code}</span>
                      <h4>{st.title}</h4>
                    </div>
                    <p>{st.question}</p>
                    <p className={styles.why}>{st.why}</p>
                    {found && <Finding finding={found} />}
                    <div className={styles.studyFoot}>
                      {n > 0 ? (
                        <button
                          type="button"
                          className={styles.linkBtn}
                          onClick={() => {
                            setStudy(st.code);
                            document
                              .getElementById("registry-h")
                              ?.scrollIntoView({ behavior: "smooth" });
                          }}
                        >
                          {n} {n === 1 ? "run" : "runs"}
                        </button>
                      ) : (
                        <span className={styles.analysisCount}>
                          {nA} {nA === 1 ? "analysis" : "analyses"}
                        </span>
                      )}
                      <code title="Write-up in the repository">{st.note}</code>
                    </div>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
        <details className={styles.key}>
          <summary>Reading run names and model codes</summary>
          <div className={styles.keyGrid}>
            <dl>
              {NAME_KEY.map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
            <dl>
              {COMPARATORS.map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
          </div>
          <p className="hint">
            Scores are uncalibrated similarities unless a run says otherwise.
            Sizes are distinct writers. Run categories: VALIDATE and EXPLORE use
            development writers; SEALED_TEST is the one-time final test.
          </p>
        </details>
      </Card>

      <Card id="registry-h" title="Run registry">
        <div className={styles.controls}>
          <label>
            Search run or experiment
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <label>
            Study
            <select value={study} onChange={(e) => setStudy(e.target.value)}>
              <option value="">All</option>
              {STUDIES.map((st) => (
                <option key={st.code} value={st.code}>
                  {st.code} · {st.title}
                </option>
              ))}
            </select>
          </label>
          <label>
            Category
            <select
              value={category}
              onChange={(e) => setCategory(e.target.value)}
            >
              <option value="">All</option>
              {uniq(data.runs.map((r) => r.run_category)).map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          <label>
            Dataset
            <select
              value={dataset}
              onChange={(e) => setDataset(e.target.value)}
            >
              <option value="">All</option>
              {uniq(data.runs.map((r) => r.dataset_source)).map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          <label>
            Evaluated split
            <select value={split} onChange={(e) => setSplit(e.target.value)}>
              <option value="">All</option>
              {uniq(data.runs.map((r) => r.split)).map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            disabled={picked.length !== 2}
            onClick={() => {
              const [a = "", b = ""] = picked;
              router.push(
                `/research/compare?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`,
              );
            }}
          >
            Compare the two ticked runs
          </button>
        </div>
        <p className="hint" role="status">
          {runs.length} of {data.runs.length} runs shown · {picked.length} of 2
          ticked for comparison
        </p>
        <div className="table-wrap">
          <table className={styles.registry}>
            <thead>
              <tr>
                <th scope="col">Compare</th>
                <th scope="col">Study</th>
                <th scope="col">Run</th>
                <th scope="col">Category</th>
                <th scope="col">Dataset</th>
                <th scope="col">Split</th>
                <th scope="col" className={styles.numCell}>
                  Authors
                </th>
                <th scope="col" className={styles.numCell}>
                  Pairs
                </th>
                <th scope="col">Generated (UTC)</th>
              </tr>
            </thead>
            <tbody>
              {runs.map((r) => {
                const pop = runPath(r.run_id, "eval_population.json");
                return (
                  <tr key={r.run_id} data-testid={`run-${r.run_id}`}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Tick ${r.run_id} for comparison`}
                        checked={picked.includes(r.run_id)}
                        onChange={() => toggle(r.run_id)}
                      />
                    </td>
                    <td className={styles.studyCell}>
                      {studyOf(r.run_id)?.title ?? "unavailable"}
                    </td>
                    <td className={styles.runId}>
                      <Link
                        href={`/research/run?id=${encodeURIComponent(r.run_id)}`}
                      >
                        {r.run_id}
                      </Link>
                      {r.dirty_tree && (
                        <span className={styles.sub}>
                          uncommitted code changes at run time
                        </span>
                      )}
                    </td>
                    <td>{r.run_category ?? "unavailable"}</td>
                    <td>{r.dataset_source ?? "unavailable"}</td>
                    <td>{r.split ?? "unavailable"}</td>
                    <td className={styles.numCell}>
                      <Num text={count(r.n_authors)} source={pop} />
                    </td>
                    <td className={styles.numCell}>
                      <Num text={count(r.n_pairs)} source={pop} />
                    </td>
                    <td className={styles.nowrap}>
                      {r.generated_at_utc?.slice(0, 16).replace("T", " ") ??
                        "unavailable"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <Source
          paths={[
            "artifacts/runs/<run_id>/manifest.json",
            "artifacts/runs/<run_id>/eval_population.json",
          ]}
        />
      </Card>

      <Card id="comparisons-h" title="Paired comparisons">
        <p className="hint">
          Differences between comparators on the same pairs, with author-grouped
          paired bootstrap intervals. Only these are model comparisons; two runs
          side by side are not.
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Comparison</th>
                <th scope="col">Runs read</th>
                <th scope="col" className={styles.numCell}>
                  Results
                </th>
              </tr>
            </thead>
            <tbody>
              {data.comparisons.map((c) => (
                <tr key={c.comparison_id}>
                  <td className={styles.runId}>
                    <Link
                      href={`/research/compare?cmp=${encodeURIComponent(c.comparison_id)}`}
                    >
                      {c.comparison_id}
                    </Link>
                  </td>
                  <td className={styles.runId}>
                    {c.run_ids.join(", ") || "unavailable"}
                  </td>
                  <td className={styles.numCell}>
                    <Num
                      text={count(c.n_results)}
                      source={`artifacts/comparisons/${c.comparison_id}/comparison.json`}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}
