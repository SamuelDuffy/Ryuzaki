"use client";

import { useEffect, useState } from "react";
import {
  INDEPENDENCE_TEXT,
  failures,
  type FailureCorpusInfo,
  type FailureQuery,
  type FailureSearchResponse,
  type FailureSearchResult,
} from "@/lib/methodFailures";
import styles from "./failures.module.css";

function Detail({ id }: { id: string }) {
  const [rec, setRec] = useState<FailureSearchResult | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    failures
      .record(id)
      .then((r) => live && setRec(r))
      .catch((e: unknown) => live && setErr(e instanceof Error ? e.message : "Could not load the record."));
    return () => {
      live = false;
    };
  }, [id]);
  if (err) return <p role="alert">{err}</p>;
  if (!rec) return <p role="status">Loading source…</p>;
  const r = rec.record;
  return (
    <section className="card" aria-label={`Source for ${r.record_id}`} data-testid="failure-detail">
      <h3>{r.record_id}: source passages</h3>
      <p>
        {rec.source_title}. <span className="hint">{rec.source_citation}</span>
      </p>
      <p className="hint">Stored from this source: {rec.rights_stored_form.replace("_", " ")} (rights verified).</p>
      <dl>
        <dt>Dataset provenance</dt>
        <dd>
          {r.dataset.name}: {r.dataset.provenance}{" "}
          {r.dataset.n_authors == null ? "Authors: not reported." : `Distinct authors: ${r.dataset.n_authors}.`}
        </dd>
        <dt>Independence basis</dt>
        <dd>{r.independence.basis}</dd>
        {r.independence.original_study_id && (
          <>
            <dt>Replicates</dt>
            <dd>{r.independence.original_study_id}</dd>
          </>
        )}
      </dl>
      {r.passages.map((p) => (
        <blockquote key={p.passage_id} className={styles.passage}>
          <span className="hint">{p.locator}</span>
          <p>{p.text}</p>
        </blockquote>
      ))}
    </section>
  );
}

export function MethodFailures() {
  const [info, setInfo] = useState<FailureCorpusInfo | null>(null);
  const [q, setQ] = useState("");
  const [method, setMethod] = useState("");
  const [conditions, setConditions] = useState<Record<string, string>>({});
  const [independence, setIndependence] = useState<string[]>([]);
  const [res, setRes] = useState<FailureSearchResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    failures.corpus().then(setInfo).catch((e: unknown) => setError(e instanceof Error ? e.message : "Could not load."));
  }, []);

  useEffect(() => {
    const query: FailureQuery = { q, method, conditions, independence };
    let live = true;
    failures
      .search(query)
      .then((r) => live && setRes(r))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : "Search failed."));
    return () => {
      live = false;
    };
  }, [q, method, conditions, independence]);

  const toggle = (l: string) =>
    setIndependence((cur) => (cur.includes(l) ? cur.filter((x) => x !== l) : [...cur, l]));

  return (
    <>
      <h1>
        Method failures <span className="tag">EXPERIMENTAL</span>
      </h1>
      <p className="hint">
        Documented failures and null results of authorship methods, from a local reference corpus. A match is
        literature to read, not evidence about your case. Every row resolves to its source passage.
      </p>
      {error && <p role="alert">{error}</p>}
      {info?.status === "unavailable" && (
        <p role="status" data-testid="corpus-unavailable">
          Corpus unavailable: {info.reason}
        </p>
      )}
      {info?.status === "ok" && (
        <p className="hint" data-testid="corpus-line">
          Corpus {info.corpus_id} version {info.corpus_version}
          {info.synthetic ? " (synthetic fixture, not real literature)" : ""}: {info.n_records} records served
          {info.n_rejected > 0 ? `, ${info.n_rejected} withheld (source rights not verified)` : ""}.
        </p>
      )}
      {info?.status === "ok" && (
        <div className={styles.controls}>
          <label>
            Search text
            <input type="search" value={q} onChange={(e) => setQ(e.target.value)} />
          </label>
          <label>
            Method
            <input type="search" value={method} onChange={(e) => setMethod(e.target.value)} />
          </label>
          {Object.entries(info.conditions).map(([factor, values]) => (
            <label key={factor}>
              {/* Sentence case, like "Search text" and "Method" beside it. */}
              {factor.charAt(0).toUpperCase() + factor.slice(1).replace(/_/g, " ")}
              <select
                value={conditions[factor] ?? ""}
                onChange={(e) => setConditions((c) => ({ ...c, [factor]: e.target.value }))}
              >
                <option value="">Any</option>
                {values.map((v) => (
                  <option key={v} value={v}>
                    {v.replace(/_/g, " ")}
                  </option>
                ))}
              </select>
            </label>
          ))}
          <fieldset>
            <legend>Independence</legend>
            {info.independence_labels.map((l) => (
              <label key={l}>
                <input type="checkbox" checked={independence.includes(l)} onChange={() => toggle(l)} />
                {INDEPENDENCE_TEXT[l] ?? l}
              </label>
            ))}
          </fieldset>
        </div>
      )}
      {res?.status === "ok" && (
        <>
          <p role="status" data-testid="result-count">
            {res.results.length} of {res.searched} records match.
            {res.excluded_condition_mismatch > 0 &&
              ` ${res.excluded_condition_mismatch} excluded: recorded under a different condition.`}
            {res.excluded_condition_unstated > 0 &&
              ` ${res.excluded_condition_unstated} excluded: condition not stated.`}
          </p>
          <div className="table-wrap">
            <table className={styles.table}>
              <thead>
                <tr>
                  <th scope="col">Record</th>
                  <th scope="col">Method and outcome</th>
                  <th scope="col">Test conditions</th>
                  <th scope="col">Independence</th>
                  <th scope="col">Dataset</th>
                  <th scope="col">Source</th>
                </tr>
              </thead>
              <tbody>
                {res.results.map((x) => {
                  const r = x.record;
                  const reused = r.independence.label.startsWith("reused") || r.independence.label === "same_investigators";
                  return (
                    <tr key={r.record_id} data-testid={`failure-${r.record_id}`}>
                      <th scope="row" className={styles.recordId}>
                        {r.record_id}
                        <span className={styles.sub}>{r.kind === "null_result" ? "null result" : "failure"}</span>
                      </th>
                      <td>
                        {r.method}
                        <span className={styles.sub}>{r.outcome}</span>
                      </td>
                      <td>{r.conditions.map((c) => `${c.factor.replace(/_/g, " ")}: ${c.value.replace(/_/g, " ")}`).join("; ")}</td>
                      <td className={reused ? styles.reused : styles.label} data-testid={`independence-${r.record_id}`}>
                        {INDEPENDENCE_TEXT[r.independence.label] ?? r.independence.label}
                      </td>
                      <td>
                        {r.dataset.name}
                        <span className={styles.sub}>
                          {r.dataset.n_authors == null ? "authors not reported" : `${r.dataset.n_authors} distinct authors`}
                        </span>
                      </td>
                      <td>
                        <button type="button" className={styles.rowButton} onClick={() => setOpen(open === r.record_id ? null : r.record_id)}>
                          {open === r.record_id ? "Hide" : "Show"} source passage
                        </button>
                        <span className={styles.sub}>{x.source_title}</span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
      {open && <Detail key={open} id={open} />}
    </>
  );
}
