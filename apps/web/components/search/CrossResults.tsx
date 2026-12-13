"use client";

// Cross-compare results: a ranked list (one account against a file) or a matrix (all against all).
import { useMemo, useState } from "react";
import Link from "next/link";
import type { CrossCompareResponse, CrossPair } from "@/lib/api/types";
import { VERDICT } from "@/components/workspace/BenchResult";
import { strength } from "@/components/workspace/WorkspaceReport";
import x from "./crossCompare.module.css";

const REASON: Record<string, string> = {
  insufficient_input: "too little text",
  insufficient_known_text: "too little known text",
  register_mismatch: "different kinds of writing",
  possible_ai_assisted_text: "possible AI text",
  no_calibration_population: "no calibration for this writing",
  no_validated_decision_policy: "mock model",
  no_score: "no score",
  evidence_between_thresholds: "between the thresholds",
  not_validated_register: "not validated for this writing",
  time_gap_not_validated: "time gap over 18 months",
  language_not_validated: "not English",
};

/** A log10 likelihood ratio as "N : 1" plus the side it favours. */
function ratio(v: number) {
  const r = 10 ** Math.abs(v);
  const n = r >= 100 ? Math.round(r).toLocaleString("en-GB") : r.toFixed(1);
  return (
    <>
      {n} : 1<small>{v >= 0 ? "for the same writer" : "for different writers"}</small>
    </>
  );
}

const pairKey = (q: string, k: string) => `${q}\u0000${k}`;

function Summary({ r }: { r: CrossCompareResponse }) {
  const n = (d: string) => r.pairs.filter((p) => p.decision === d).length;
  return (
    <div className={x.summary}>
      <span>
        <b>{r.pairs.length.toLocaleString()}</b> pairs
      </span>
      <span className={x.cSUPPORTS}>
        <b>{n("SUPPORTS")}</b> supports
      </span>
      <span className={x.cINCONSISTENT}>
        <b>{n("INCONSISTENT")}</b> inconsistent
      </span>
      <span className={x.cINCONCLUSIVE}>
        <b>{n("INCONCLUSIVE")}</b> inconclusive
      </span>
      {r.elapsed_ms != null && <span className={x.muted}>{(r.elapsed_ms / 1000).toFixed(1)} s</span>}
    </div>
  );
}

function Chip({ p }: { p: CrossPair }) {
  return (
    <span className={`${x.chip} ${x[`v${p.decision}`]}`} title={p.abstention_reason ? REASON[p.abstention_reason] ?? p.abstention_reason : undefined}>
      {VERDICT[p.decision]}
      {p.log10_likelihood_ratio != null && p.decision !== "INCONCLUSIVE" && <em>{strength(p.log10_likelihood_ratio)}</em>}
    </span>
  );
}

/** Diverging bar for log10 LR, -4..+4; blue right = same writer more likely. */
function LrBar({ v }: { v: number | null }) {
  if (v == null) return <span className={x.lrNone}>no ratio</span>;
  const w = Math.min(4, Math.abs(v)) / 4;
  return (
    <span className={x.lr} title={`log10 likelihood ratio ${v.toFixed(2)}`}>
      <span className={x.lrMid} />
      <span className={v >= 0 ? x.lrPos : x.lrNeg} style={{ width: `${w * 50}%` }} />
    </span>
  );
}

export function Ranked({ result, bench }: { result: CrossCompareResponse; bench: (p: CrossPair) => string }) {
  const [all, setAll] = useState(false);
  const rows = all ? result.pairs : result.pairs.slice(0, 12);
  const hasLr = result.pairs.some((p) => p.log10_likelihood_ratio != null);
  return (
    <section className={x.panel} aria-labelledby="rank-h">
      <div className={x.resHead}>
        <h2 id="rank-h">
          Closest to <span className={x.pillQ}>{result.pairs[0]?.questioned}</span>
        </h2>
        <Summary r={result} />
      </div>
      <ol className={x.list}>
        {rows.map((p, i) => (
          <li key={p.candidate}>
            <span className={x.rank}>{i + 1}</span>
            <span className={x.who}>
              <span className={x.pill}>{p.candidate}</span>
              <span className={x.muted}>{p.n_candidate} msgs</span>
            </span>
            <Chip p={p} />
            {hasLr ? <LrBar v={p.log10_likelihood_ratio} /> : <SimBar v={p.similarity} />}
            <Link className={x.go} href={bench(p)}>
              Bench
            </Link>
          </li>
        ))}
      </ol>
      {result.pairs.length > rows.length && (
        <button type="button" className={x.more} onClick={() => setAll(true)}>
          Show all {result.pairs.length}
        </button>
      )}
      {hasLr && (
        <p className={x.legend}>
          <span className={x.lrKey}>
            <i className={x.kNeg} /> different writers more likely
          </span>
          <span className={x.lrKey}>
            <i className={x.kPos} /> same writer more likely
          </span>
        </p>
      )}
    </section>
  );
}

function SimBar({ v }: { v: number | null }) {
  if (v == null) return <span className={x.lrNone}>no score</span>;
  return (
    <span className={x.sim} title="uncalibrated similarity, not a probability">
      <span style={{ width: `${Math.max(0, Math.min(1, v)) * 100}%` }} />
    </span>
  );
}

export function Matrix({ result, sameFile, bench }: { result: CrossCompareResponse; sameFile: boolean; bench: (p: CrossPair) => string }) {
  const byKey = useMemo(() => new Map(result.pairs.map((p) => [pairKey(p.questioned, p.candidate), p])), [result]);
  const hasLr = result.pairs.some((p) => p.log10_likelihood_ratio != null);
  const [mode, setMode] = useState<"result" | "similarity">(hasLr ? "result" : "similarity");
  // Rows: questioned accounts, strongest first. Columns: candidates in file order.
  const best = useMemo(() => {
    const m = new Map<string, CrossPair>();
    for (const p of result.pairs) if (!m.has(p.questioned)) m.set(p.questioned, p); // pairs come best first
    return m;
  }, [result]);
  const rows = [...best.keys()];
  const usableCols = result.accounts.filter((a) => a.side === "candidate" && a.usable).map((a) => a.account);
  const cols = sameFile ? [...rows, ...usableCols.filter((c) => !rows.includes(c))] : usableCols;
  const sims = result.pairs.map((p) => p.similarity).filter((v): v is number => v != null);
  const [lo, hi] = sims.length ? [Math.min(...sims), Math.max(...sims)] : [0, 1];
  const [sel, setSel] = useState<CrossPair | null>(result.pairs[0] ?? null);
  const cell = Math.max(14, Math.min(44, Math.floor(620 / Math.max(cols.length, 1))));

  const fill = (p: CrossPair | undefined): { background: string } => {
    if (!p) return { background: "transparent" };
    if (mode === "similarity") {
      const t = p.similarity == null || hi === lo ? 0 : (p.similarity - lo) / (hi - lo);
      return { background: `rgba(19, 33, 58, ${0.06 + 0.88 * t})` };
    }
    const a = p.log10_likelihood_ratio == null ? 0 : Math.min(1, Math.abs(p.log10_likelihood_ratio) / 4);
    if (p.decision === "SUPPORTS") return { background: `rgba(28, 95, 166, ${0.35 + 0.65 * a})` };
    if (p.decision === "INCONSISTENT") return { background: `rgba(168, 74, 10, ${0.1 + 0.35 * a})` };
    return { background: "#e9ecf0" };
  };

  const rank = sel ? result.pairs.filter((p) => p.questioned === sel.questioned).findIndex((p) => p.candidate === sel.candidate) + 1 : 0;

  return (
    <section className={x.panel} aria-labelledby="mx-h">
      <div className={x.resHead}>
        <h2 id="mx-h">All against all</h2>
        <Summary r={result} />
      </div>
      <div className={x.mxTools}>
        <div className={x.toggle} role="group" aria-label="Colour cells by">
          <button type="button" aria-pressed={mode === "result"} disabled={!hasLr} onClick={() => setMode("result")}>
            Result
          </button>
          <button type="button" aria-pressed={mode === "similarity"} onClick={() => setMode("similarity")}>
            Similarity
          </button>
        </div>
        <span className={x.muted}>Rows: questioned accounts, strongest first. Ringed: each row’s top match.</span>
      </div>
      <div className={x.mxWrap}>
        <div className={x.mxScroll}>
          <table className={x.mx} style={{ ["--cell" as string]: `${cell}px` }}>
            <thead>
              <tr>
                <th className={x.corner} />
                {cols.map((c) => (
                  <th key={c} scope="col" className={x.colH}>
                    <span>{c}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r}>
                  <th scope="row" className={x.rowH}>
                    {r}
                  </th>
                  {cols.map((c) => {
                    const p = byKey.get(pairKey(r, c));
                    if (!p)
                      return <td key={c} className={sameFile && r === c ? x.self : x.empty} aria-label={sameFile && r === c ? "same account" : "not compared"} />;
                    const top = best.get(r)?.candidate === c;
                    const on = sel?.questioned === r && sel.candidate === c;
                    return (
                      <td key={c}>
                        <button
                          type="button"
                          className={`${x.cellBtn} ${top ? x.top : ""} ${on ? x.on : ""}`}
                          style={fill(p)}
                          onClick={() => setSel(p)}
                          aria-label={`${r} against ${c}: ${VERDICT[p.decision]}`}
                          title={`${r} × ${c} · ${VERDICT[p.decision]}${p.similarity != null ? ` · similarity ${p.similarity.toFixed(2)}` : ""}`}
                        />
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <aside className={x.detail} aria-live="polite">
          {sel ? <PairDetail sel={sel} rank={rank} of={cols.length - (sameFile ? 1 : 0)} bench={bench} /> : <p className={x.muted}>Pick a square.</p>}
        </aside>
      </div>
      <div className={x.legend}>
        {mode === "result" ? (
          <>
            <span className={x.lrKey}><i style={{ background: "rgba(28,95,166,0.9)" }} /> supports (darker = stronger)</span>
            <span className={x.lrKey}><i style={{ background: "rgba(168,74,10,0.35)" }} /> inconsistent</span>
            <span className={x.lrKey}><i style={{ background: "#e9ecf0" }} /> inconclusive</span>
          </>
        ) : (
          <span className={x.lrKey}>
            <i className={x.simKey} /> uncalibrated similarity, {lo.toFixed(2)} to {hi.toFixed(2)} (not a probability)
          </span>
        )}
      </div>
      <Strongest pairs={result.pairs} bench={bench} onPick={setSel} />
    </section>
  );
}

function Strongest({ pairs, bench, onPick }: { pairs: CrossPair[]; bench: (p: CrossPair) => string; onPick: (p: CrossPair) => void }) {
  const top = pairs.filter((p) => p.decision === "SUPPORTS").slice(0, 6);
  const list = top.length ? top : pairs.slice(0, 5);
  return (
    <div className={x.strong}>
      <h3>{top.length ? "Pairs that support a common writer" : "Most alike pairs"}</h3>
      <ol className={x.list}>
        {list.map((p, i) => (
          <li key={pairKey(p.questioned, p.candidate)}>
            <span className={x.rank}>{i + 1}</span>
            <button type="button" className={x.pairBtn} onClick={() => onPick(p)}>
              <span className={x.pillQ}>{p.questioned}</span>
              <span className={x.muted}>×</span>
              <span className={x.pill}>{p.candidate}</span>
            </button>
            <Chip p={p} />
            {p.log10_likelihood_ratio != null ? <LrBar v={p.log10_likelihood_ratio} /> : <SimBar v={p.similarity} />}
            <Link className={x.go} href={bench(p)}>
              Bench
            </Link>
          </li>
        ))}
      </ol>
    </div>
  );
}

function PairDetail({ sel, rank, of, bench }: { sel: CrossPair; rank: number; of: number; bench: (p: CrossPair) => string }) {
  return (
    <>
      <div className={x.pairNames}>
        <span className={x.pillQ}>{sel.questioned}</span>
        <span className={x.muted}>against</span>
        <span className={x.pill}>{sel.candidate}</span>
      </div>
      <Chip p={sel} />
      {sel.abstention_reason && <p className={x.muted}>Why: {REASON[sel.abstention_reason] ?? sel.abstention_reason}</p>}
      <dl className={x.facts}>
        <div>
          <dt>Rank in its row</dt>
          <dd>
            {rank} of {of}
          </dd>
        </div>
        <div>
          <dt>Likelihood ratio</dt>
          <dd>{sel.log10_likelihood_ratio == null ? "none" : ratio(sel.log10_likelihood_ratio)}</dd>
        </div>
        <div>
          <dt>Similarity</dt>
          <dd>{sel.similarity == null ? "none" : sel.similarity.toFixed(2)}</dd>
        </div>
        <div>
          <dt>Messages</dt>
          <dd>
            {sel.n_questioned} / {sel.n_candidate}
          </dd>
        </div>
      </dl>
      {sel.calibration_population && <p className={x.muted}>Calibrated on {sel.calibration_population}.</p>}
      <Link className={x.run} href={bench(sel)}>
        Open on the bench
      </Link>
    </>
  );
}
