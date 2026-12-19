"use client";

// ER01: search published decisions, open the exact paragraph behind a pinpoint citation.
// All state that matters is in the URL (q, jurisdiction, from, to, decision, para) so a citation
// is a link. The search text travels in a POST body, never in an API URL.
import { useEffect, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  EXCLUSION_LABELS,
  PrecedentError,
  precedents,
  splitSnippet,
  type PrecedentCollection,
  type PrecedentDecision,
  type PrecedentSearch,
} from "@/lib/precedents";
import styles from "./precedents.module.css";

const fail = (e: unknown) => (e instanceof PrecedentError ? e.message : "Something went wrong.");

export function Precedents() {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const q = params.get("q") ?? "";
  const jurisdiction = params.get("jurisdiction") ?? "";
  const from = params.get("from") ?? "";
  const to = params.get("to") ?? "";
  const decisionId = params.get("decision") ?? "";
  const para = Number(params.get("para")) || 0;

  const [collection, setCollection] = useState<PrecedentCollection | null>(null);
  const [results, setResults] = useState<PrecedentSearch | null>(null);
  const [decision, setDecision] = useState<PrecedentDecision | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draft, setDraft] = useState({ q, jurisdiction, from, to });
  const targetRef = useRef<HTMLLIElement | null>(null);

  useEffect(() => {
    precedents.collection().then(setCollection, (e) => setError(fail(e)));
  }, []);

  useEffect(() => {
    if (!q) {
      setResults(null);
      return;
    }
    let live = true;
    precedents
      .search({
        query: q,
        jurisdiction: jurisdiction || undefined,
        decided_from: from || undefined,
        decided_to: to || undefined,
      })
      .then(
        (r) => live && (setResults(r), setError(null)),
        (e) => live && (setResults(null), setError(fail(e))),
      );
    return () => {
      live = false;
    };
  }, [q, jurisdiction, from, to]);

  useEffect(() => {
    if (!decisionId) {
      setDecision(null);
      return;
    }
    let live = true;
    precedents.decision(decisionId).then(
      (d) => live && setDecision(d),
      (e) => live && (setDecision(null), setError(fail(e))),
    );
    return () => {
      live = false;
    };
  }, [decisionId]);

  useEffect(() => {
    if (decision && para && targetRef.current) {
      targetRef.current.scrollIntoView({ block: "center" });
      targetRef.current.focus({ preventScroll: true });
    }
  }, [decision, para]);

  const href = (extra: Record<string, string>) => {
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries({ q, jurisdiction, from, to, ...extra })) if (v) p.set(k, v);
    return `${path}?${p.toString()}`;
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const p = new URLSearchParams();
    for (const [k, v] of Object.entries(draft)) if (v.trim()) p.set(k, v.trim());
    router.push(`${path}?${p.toString()}`);
  };

  return (
    <>
      <h1>Precedents</h1>
      <p className={styles.notice}>
        <strong>Research and citation only.</strong> This page does not predict admissibility or how a court would
        decide, and nothing here is case evidence or is added to a case. Search published decisions held on this
        computer.
      </p>

      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}

      <section className="card" aria-labelledby="search-h">
        <h2 id="search-h">Search</h2>
        <form className={styles.form} onSubmit={submit} role="search">
          <label>
            Search (words, &quot;phrases&quot;, AND, OR, NOT)
            <input type="search" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} required />
          </label>
          <label>
            Jurisdiction
            <select value={draft.jurisdiction} onChange={(e) => setDraft({ ...draft, jurisdiction: e.target.value })}>
              <option value="">Any</option>
              {collection?.jurisdictions.map((j) => (
                <option key={j} value={j}>
                  {j}
                </option>
              ))}
            </select>
          </label>
          <label>
            Decided from
            <input type="date" value={draft.from} onChange={(e) => setDraft({ ...draft, from: e.target.value })} />
          </label>
          <label>
            Decided to
            <input type="date" value={draft.to} onChange={(e) => setDraft({ ...draft, to: e.target.value })} />
          </label>
          <button type="submit">Search</button>
        </form>

        {results && (
          <div aria-live="polite">
            <p className="hint" data-testid="result-count">
              {results.n_paragraphs} passage{results.n_paragraphs === 1 ? "" : "s"} in {results.n_decisions} decision
              {results.n_decisions === 1 ? "" : "s"}.
            </p>
            {results.n_decisions > 0 && (
              <div className="table-wrap">
                <table aria-label="Matching passages">
                  <thead>
                    <tr>
                      <th scope="col">Decision</th>
                      <th scope="col">Pinpoint citation</th>
                      <th scope="col">Court</th>
                      <th scope="col">Decided</th>
                      <th scope="col">Passage</th>
                    </tr>
                  </thead>
                  <tbody>
                    {results.results.flatMap((d) =>
                      d.hits.map((h) => (
                        <tr key={`${d.decision_id}-${h.paragraph}`} data-testid={`hit-${d.decision_id}`} className={styles.hit}>
                          <th scope="row">{d.case_name}</th>
                          <td>
                            <Link href={href({ decision: d.decision_id, para: String(h.paragraph) })}>{h.pinpoint}</Link>
                          </td>
                          <td>
                            {d.court}
                            <span className="hint"> · {d.jurisdiction}</span>
                          </td>
                          <td>{d.decided_on}</td>
                          <td className={styles.passage}>
                            {splitSnippet(h.snippet).map((s, i) => (s.hit ? <mark key={i}>{s.text}</mark> : <span key={i}>{s.text}</span>))}
                          </td>
                        </tr>
                      )),
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </section>

      {decision && (
        <section className="card" aria-labelledby="decision-h" data-testid="decision">
          <h2 id="decision-h">{decision.case_name}</h2>
          <p>
            {decision.citation} · {decision.court} · {decision.jurisdiction} · decided {decision.decided_on}
          </p>
          <dl className={styles.facts}>
            <dt>Source</dt>
            <dd>
              {decision.source.description}
              {decision.source.uri ? <> ({decision.source.uri})</> : null}
            </dd>
            <dt>Local copy</dt>
            <dd>
              <code>{decision.source.local_pointer}</code> in the corpus folder
            </dd>
            <dt>Retrieved</dt>
            <dd>{decision.source.retrieved_on}</dd>
            <dt>Licence</dt>
            <dd>
              {decision.license.license_id}: {decision.license.terms}
            </dd>
          </dl>
          <ol className={styles.paragraphs} aria-label="Paragraphs">
            {decision.paragraphs.map((p) => {
              const on = p.number === para;
              return (
                <li
                  key={p.number}
                  id={`p${p.number}`}
                  ref={on ? targetRef : undefined}
                  tabIndex={on ? -1 : undefined}
                  className={`${styles.para} ${on ? styles.target : ""}`}
                  aria-current={on ? "location" : undefined}
                  data-testid={`para-${p.number}`}
                >
                  <span className={styles.num}>[{p.number}]</span>
                  <p>{p.text}</p>
                </li>
              );
            })}
          </ol>
        </section>
      )}

      {collection && (
        <section className="card" aria-labelledby="collection-h">
          <h2 id="collection-h">Collection</h2>
          <p className="hint">
            {collection.description}. {collection.n_bundled} decision{collection.n_bundled === 1 ? "" : "s"} available
            {collection.n_excluded > 0 && `, ${collection.n_excluded} excluded`}. A decision is available only when its
            manifest records permission to redistribute it under a compatible licence.
          </p>
          {collection.excluded.length > 0 && (
            <div className="table-wrap">
              <table data-testid="excluded" aria-label="Excluded decisions">
                <thead>
                  <tr>
                    <th scope="col">Excluded decision</th>
                    <th scope="col">Reason</th>
                  </tr>
                </thead>
                <tbody>
                  {collection.excluded.map((e) => (
                    <tr key={e.decision_id}>
                      <th scope="row">{e.citation}</th>
                      <td>{EXCLUSION_LABELS[e.reason] ?? e.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
    </>
  );
}
