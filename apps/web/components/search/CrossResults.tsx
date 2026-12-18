"use client";

// Cross-compare results: a list (one account against a file) or a matrix (all against all).
// Everything here is exploratory screening, never a finding: each pair shows how strongly its
// writing favours one proposition over the other against that pair's own reference population.
// No categorical verdicts, no "best match", and no ordering across reference populations, since
// likelihood ratios calibrated on different populations are not comparable.
import { useMemo, useState } from "react";
import Link from "next/link";
import type { CrossCompareResponse, CrossPair } from "@/lib/api/types";
import { times } from "@/lib/reportFormat";
import { enfsiSentence, strengthOf, type Strength } from "@/lib/semantics";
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
  time_gap_not_validated: "time gap not validated",
  language_not_validated: "not English",
  time_gap_unknown: "time gap unknown",
  message_counts_not_validated: "message counts not validated",
  genre_not_confirmed: "declared genre not confirmed",
  coverage_metadata_missing: "validation coverage not recorded",
  evidence_not_comparable: "largely the same text",
  same_conversation_not_validated: "same conversation, not validated",
  conversation_separation_unknown: "conversation separation unknown",
};
/** Abstention reasons that only concern the (suppressed) categorical decision, not the ratio. */
const DECISION_ONLY = new Set(["evidence_between_thresholds"]);
const reasonText = (r: string | null) => (r ? (REASON[r] ?? r) : null);

/** How one pair's likelihood ratio reads. An LR is shown only with its reference population. */
export type LrState =
  | { kind: "unavailable"; reason: string | null }
  | { kind: "neutral"; log10: number; population: string }
  | { kind: "same" | "different"; log10: number; band: Exclude<Strength, "no">; population: string };

export function lrState(p: CrossPair): LrState {
  const v = p.log10_likelihood_ratio;
  const population = p.calibration_population?.trim();
  if (v == null) return { kind: "unavailable", reason: reasonText(p.abstention_reason) };
  if (!population) return { kind: "unavailable", reason: "no reference population recorded" };
  const band = strengthOf(v);
  if (band === "no") return { kind: "neutral", log10: v, population };
  return { kind: v > 0 ? "same" : "different", log10: v, band, population };
}

const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** One line: how strongly the writing favours which proposition, against which population. */
export function lrLine(st: LrState): string {
  switch (st.kind) {
    case "unavailable":
      return st.reason ? `No likelihood ratio: ${st.reason}` : "No likelihood ratio";
    case "neutral":
      return `Favours neither proposition (reference: ${st.population})`;
    case "same":
      return `${cap(st.band)} support for the same writer over a different writer from ${st.population}`;
    case "different":
      return `${cap(st.band)} support for a different writer from ${st.population} over the same writer`;
  }
}

/** A log10 likelihood ratio as "N : 1" plus the proposition it favours. */
function ratio(st: Exclude<LrState, { kind: "unavailable" }>) {
  const n = times(st.log10); // overflow-safe: a finite LR is never written as infinite
  const side = { neutral: "too close to 1 to favour either", same: "for the same writer", different: "for a different writer" }[st.kind];
  return (
    <>
      {n} : 1<small>{side}</small>
    </>
  );
}

const pairKey = (q: string, k: string) => `${q}\u0000${k}`;
const NO_LR = "\u0000none";
const groupOf = (p: CrossPair) => {
  const st = lrState(p);
  return st.kind === "unavailable" ? NO_LR : st.population;
};

/** Distinct reference populations behind the pairs that have a usable likelihood ratio. */
function populationsOf(pairs: CrossPair[]): string[] {
  return [...new Set(pairs.map(groupOf).filter((g) => g !== NO_LR))];
}

function Exploratory() {
  return <span className={x.explore}>Exploratory</span>;
}

function Summary({ r }: { r: CrossCompareResponse }) {
  const pops = populationsOf(r.pairs);
  return (
    <div className={x.summary}>
      <span>
        <b>{r.pairs.length.toLocaleString()}</b> {r.pairs.length === 1 ? "pair" : "pairs"}
      </span>
      <span>
        <b>{pops.length}</b> reference {pops.length === 1 ? "population" : "populations"}
      </span>
      {r.elapsed_ms != null && <span className={x.muted}>{(r.elapsed_ms / 1000).toFixed(1)} s</span>}
    </div>
  );
}

function MixedNote({ pops }: { pops: string[] }) {
  if (pops.length < 2) return null;
  return (
    <p className={x.mixed} role="note">
      These pairs use {pops.length} reference populations ({pops.join("; ")}). Likelihood ratios from different
      populations are not comparable, so pairs are grouped by population and never ranked across groups.
    </p>
  );
}

/** Diverging bar for log10 LR, -4..+4: right favours the same writer, left a different writer. */
function LrBar({ st }: { st: LrState }) {
  if (st.kind === "unavailable") return <span className={x.lrNone}>no ratio</span>;
  const w = Math.min(4, Math.abs(st.log10)) / 4;
  return (
    <span className={x.lr} title={`log10 likelihood ratio ${st.log10.toFixed(2)} (reference: ${st.population})`} aria-hidden="true">
      <span className={x.lrMid} />
      <span className={st.log10 >= 0 ? x.lrPos : x.lrNeg} style={{ width: `${w * 50}%` }} />
    </span>
  );
}

/** Raw similarity, labelled on its own: never a probability, never a ratio. */
function Similarity({ v }: { v: number | null }) {
  return (
    <span className={x.simVal} title="uncalibrated similarity, not a probability">
      <small>Uncalibrated similarity</small>
      {v == null ? "none" : v.toFixed(2)}
    </span>
  );
}

export function Ranked({ result, bench }: { result: CrossCompareResponse; bench: (p: CrossPair) => string }) {
  const [all, setAll] = useState(false);
  const pops = populationsOf(result.pairs);
  // Group by reference population (service order kept inside each group); no ratio goes last.
  const ordered = useMemo(() => {
    const order = [...populationsOf(result.pairs), NO_LR];
    return order.flatMap((g) => result.pairs.filter((p) => groupOf(p) === g));
  }, [result]);
  const shown = all ? ordered : ordered.slice(0, 12);
  const groups = [...new Set(shown.map(groupOf))].map((g) => ({ g, pairs: shown.filter((p) => groupOf(p) === g) }));
  return (
    <section className={x.panel} aria-labelledby="rank-h">
      <div className={x.resHead}>
        <h2 id="rank-h">
          <Exploratory />
          <span className={x.pillQ}>{result.pairs[0]?.questioned}</span> against every account
        </h2>
        <Summary r={result} />
      </div>
      <MixedNote pops={pops} />
      {groups.map(({ g, pairs }) => (
        <div key={g} className={x.group}>
          <h3>{g === NO_LR ? "No likelihood ratio" : `Reference population: ${g}`}</h3>
          <ol className={x.list}>
            {pairs.map((p) => {
              const st = lrState(p);
              return (
                <li key={p.candidate}>
                  <span className={x.who}>
                    <span className={x.pill}>{p.candidate}</span>
                    <span className={x.muted}>{p.n_candidate} msgs · exploratory</span>
                  </span>
                  <span className={x.lrText}>{lrLine(st)}</span>
                  <LrBar st={st} />
                  <Similarity v={p.similarity} />
                  <Link className={x.go} href={bench(p)}>
                    Bench
                  </Link>
                </li>
              );
            })}
          </ol>
        </div>
      ))}
      {ordered.length > shown.length && (
        <button type="button" className={x.more} onClick={() => setAll(true)}>
          Show all {ordered.length}
        </button>
      )}
      {pops.length > 0 && (
        <p className={x.legend}>
          <span className={x.lrKey}>
            <i className={x.kNeg} /> favours a different writer
          </span>
          <span className={x.lrKey}>
            <i className={x.kPos} /> favours the same writer
          </span>
          <span>Each bar is read against its own reference population.</span>
        </p>
      )}
    </section>
  );
}

export function Matrix({ result, sameFile, bench }: { result: CrossCompareResponse; sameFile: boolean; bench: (p: CrossPair) => string }) {
  const byKey = useMemo(() => new Map(result.pairs.map((p) => [pairKey(p.questioned, p.candidate), p])), [result]);
  const pops = populationsOf(result.pairs);
  const hasLr = pops.length > 0;
  const [mode, setMode] = useState<"lr" | "similarity">(hasLr ? "lr" : "similarity");
  // Rows: questioned accounts in file order (never sorted by score). Columns: candidates in file order.
  const rows = useMemo(() => {
    const inPairs = new Set(result.pairs.map((p) => p.questioned));
    const listed = result.accounts.filter((a) => a.side === "questioned" && inPairs.has(a.account)).map((a) => a.account);
    return [...listed, ...[...inPairs].filter((q) => !listed.includes(q))];
  }, [result]);
  const usableCols = result.accounts.filter((a) => a.side === "candidate" && a.usable).map((a) => a.account);
  const cols = sameFile ? [...rows, ...usableCols.filter((c) => !rows.includes(c))] : usableCols;
  const sims = result.pairs.map((p) => p.similarity).filter((v): v is number => v != null);
  const [lo, hi] = sims.length ? [Math.min(...sims), Math.max(...sims)] : [0, 1];
  const [sel, setSel] = useState<CrossPair | null>(null);
  const cell = Math.max(14, Math.min(44, Math.floor(620 / Math.max(cols.length, 1))));

  const fill = (p: CrossPair): { background: string; boxShadow?: string } => {
    if (mode === "similarity") {
      const t = p.similarity == null || hi === lo ? 0 : (p.similarity - lo) / (hi - lo);
      return { background: `rgba(19, 33, 58, ${0.06 + 0.88 * t})` };
    }
    const st = lrState(p);
    if (st.kind === "unavailable") return { background: "transparent", boxShadow: "inset 0 0 0 1px var(--rule)" };
    const a = Math.min(1, Math.abs(st.log10) / 4);
    if (st.kind === "same") return { background: `rgba(28, 95, 166, ${0.35 + 0.65 * a})` };
    if (st.kind === "different") return { background: `rgba(168, 74, 10, ${0.1 + 0.35 * a})` };
    return { background: "#e9ecf0" };
  };

  return (
    <section className={x.panel} aria-labelledby="mx-h">
      <div className={x.resHead}>
        <h2 id="mx-h">
          <Exploratory />
          All against all
        </h2>
        <Summary r={result} />
      </div>
      <MixedNote pops={pops} />
      <div className={x.mxTools}>
        <div className={x.toggle} role="group" aria-label="Colour cells by">
          <button type="button" aria-pressed={mode === "lr"} disabled={!hasLr} onClick={() => setMode("lr")}>
            Likelihood ratio
          </button>
          <button type="button" aria-pressed={mode === "similarity"} onClick={() => setMode("similarity")}>
            Uncalibrated similarity
          </button>
        </div>
        <span className={x.muted}>Rows: questioned accounts. Columns: accounts compared against. Both in file order.</span>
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
                    const on = sel?.questioned === r && sel.candidate === c;
                    const line = lrLine(lrState(p));
                    return (
                      <td key={c}>
                        <button
                          type="button"
                          className={`${x.cellBtn} ${on ? x.on : ""}`}
                          style={fill(p)}
                          onClick={() => setSel(p)}
                          aria-label={`${r} against ${c} (exploratory): ${line}`}
                          title={`${r} × ${c} · exploratory · ${line}${p.similarity != null ? ` · uncalibrated similarity ${p.similarity.toFixed(2)}` : ""}`}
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
          {sel ? <PairDetail sel={sel} bench={bench} /> : <p className={x.muted}>Pick a square to see that pair.</p>}
        </aside>
      </div>
      <div className={x.legend}>
        {mode === "lr" ? (
          <>
            <span className={x.lrKey}><i style={{ background: "rgba(28,95,166,0.9)" }} /> favours the same writer (darker = stronger)</span>
            <span className={x.lrKey}><i style={{ background: "rgba(168,74,10,0.35)" }} /> favours a different writer</span>
            <span className={x.lrKey}><i style={{ background: "#e9ecf0" }} /> favours neither</span>
            <span className={x.lrKey}><i className={x.kNone} /> no likelihood ratio</span>
          </>
        ) : (
          <span className={x.lrKey}>
            <i className={x.simKey} /> uncalibrated similarity, {lo.toFixed(2)} to {hi.toFixed(2)} (not a probability)
          </span>
        )}
      </div>
    </section>
  );
}

function PairDetail({ sel, bench }: { sel: CrossPair; bench: (p: CrossPair) => string }) {
  const st = lrState(sel);
  const caution = st.kind !== "unavailable" && sel.abstention_reason && !DECISION_ONLY.has(sel.abstention_reason) ? reasonText(sel.abstention_reason) : null;
  return (
    <>
      <div className={x.pairNames}>
        <Exploratory />
        <span className={x.pillQ}>{sel.questioned}</span>
        <span className={x.muted}>against</span>
        <span className={x.pill}>{sel.candidate}</span>
      </div>
      {st.kind === "unavailable" ? (
        <p>No likelihood ratio for this pair.{st.reason && <span className={x.muted}> Why: {st.reason}</span>}</p>
      ) : (
        <p>{enfsiSentence(st.kind === "neutral" ? "no" : st.band, st.log10 >= 0, st.population)}</p>
      )}
      {caution && <p className={x.muted}>Caution: {caution}</p>}
      <dl className={x.facts}>
        <div>
          <dt>Likelihood ratio</dt>
          <dd>{st.kind === "unavailable" ? "none" : ratio(st)}</dd>
        </div>
        <div>
          <dt>Uncalibrated similarity</dt>
          <dd>
            {sel.similarity == null ? "none" : sel.similarity.toFixed(2)}
            <small>not a probability</small>
          </dd>
        </div>
        <div>
          <dt>Messages</dt>
          <dd>
            {sel.n_questioned} / {sel.n_candidate}
          </dd>
        </div>
      </dl>
      {st.kind !== "unavailable" && <p className={x.muted}>Reference population: {st.population}.</p>}
      <p className={x.muted}>Exploratory screening: weighs this pair’s writing only, not a finding.</p>
      <Link className={x.run} href={bench(sel)}>
        Open on the bench
      </Link>
    </>
  );
}
