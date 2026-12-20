"use client";

// Cross-compare results: a table per reference population (one account against a file) or a
// matrix (all against all). Everything here is exploratory screening, never a finding: each pair
// shows how strongly its writing favours one proposition over the other against that pair's own
// reference population. No categorical verdicts, no "best match", and no ordering across
// reference populations (likelihood ratios calibrated on different populations are not
// comparable). Raw similarity is "uncalibrated similarity", never a probability. A pair opens in
// the inspector (PairDetail) and goes to Compare as a draft for confirmation.
import { useMemo, useState } from "react";
import type { CrossCompareResponse, CrossPair } from "@/lib/api/types";
import { times } from "@/lib/reportFormat";
import { enfsiSentence, strengthOf, type Strength } from "@/lib/semantics";
import { AvailabilityState, Button, ButtonLink, DataTable, Facts, InspectorSection, Panel, type Column } from "@/components/ui";
import { Segmented } from "@/components/case/analysis/kit";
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
const reasonText = (r: string | null | undefined) => (r ? (REASON[r] ?? r) : null);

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
function Ratio({ st }: { st: LrState }) {
  if (st.kind === "unavailable") return <>none</>;
  const side = { neutral: "too close to 1 to favour either", same: "for the same writer", different: "for a different writer" }[st.kind];
  return (
    <span className={x.ratio}>
      {times(st.log10)} : 1<small>{side}</small>
    </span>
  );
}

const pairKey = (q: string, k: string) => `${q}\u0000${k}`;
export const pairId = (p: CrossPair) => pairKey(p.questioned, p.candidate);
const NO_LR = "\u0000none";
const groupOf = (p: CrossPair) => {
  const st = lrState(p);
  return st.kind === "unavailable" ? NO_LR : st.population;
};

/** Distinct reference populations behind the pairs that have a usable likelihood ratio. */
function populationsOf(pairs: CrossPair[]): string[] {
  return [...new Set(pairs.map(groupOf).filter((g) => g !== NO_LR))];
}

function summary(r: CrossCompareResponse): string {
  const pops = populationsOf(r.pairs);
  return [
    `${r.pairs.length.toLocaleString()} ${r.pairs.length === 1 ? "pair" : "pairs"}`,
    `${pops.length} reference ${pops.length === 1 ? "population" : "populations"}`,
    r.elapsed_ms != null ? `${(r.elapsed_ms / 1000).toFixed(1)} s` : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

function MixedNote({ pops }: { pops: string[] }) {
  if (pops.length < 2) return null;
  return (
    <AvailabilityState kind="insufficient" inline title="Several reference populations" role="note">
      These pairs use {pops.length} reference populations ({pops.join("; ")}). Likelihood ratios from different populations are not comparable, so
      pairs are grouped by population and never ranked across groups.
    </AvailabilityState>
  );
}

type Sel = { selected: CrossPair | null; onSelect: (p: CrossPair | null) => void; bench: (p: CrossPair) => string };

export function Ranked({ result, bench, selected, onSelect }: { result: CrossCompareResponse } & Sel) {
  const [all, setAll] = useState(false);
  const pops = populationsOf(result.pairs);
  // Grouped by reference population (service order kept inside each group); no ratio goes last.
  const ordered = useMemo(() => {
    const order = [...populationsOf(result.pairs), NO_LR];
    return order.flatMap((g) => result.pairs.filter((p) => groupOf(p) === g));
  }, [result]);
  const shown = all ? ordered : ordered.slice(0, 12);
  const groups = [...new Set(shown.map(groupOf))].map((g) => ({ g, pairs: shown.filter((p) => groupOf(p) === g) }));
  const cols: Column<CrossPair>[] = [
    {
      id: "c",
      header: "Candidate",
      cell: (p) => (
        <>
          <b className={x.cellMain}>{p.candidate}</b>
          <span className={x.cellSub}>{p.n_candidate} msgs · exploratory</span>
        </>
      ),
      width: "20%",
    },
    { id: "l", header: "Reading", cell: (p) => <span title={lrLine(lrState(p))}>{lrLine(lrState(p))}</span> },
    { id: "r", header: "Likelihood ratio", cell: (p) => <Ratio st={lrState(p)} />, width: "170px" },
    { id: "s", header: "Uncalibrated similarity", cell: (p) => (p.similarity == null ? "none" : p.similarity.toFixed(2)), align: "end", width: "120px" },
    {
      id: "go",
      header: <span className={x.muted}>Compare</span>,
      headerText: "Compare",
      cell: (p) => (
        <ButtonLink small href={bench(p)} icon="compare" onClick={(e) => e.stopPropagation()} aria-label="Open as Compare draft">
          Draft
        </ButtonLink>
      ),
      width: "96px",
    },
  ];
  return (
    <Panel title={`Exploratory · ${result.pairs[0]?.questioned ?? ""} against every account`} titleId="rank-h" meta={summary(result)} flush>
      <MixedNote pops={pops} />
      {groups.map(({ g, pairs }) => (
        <div key={g} className={x.group}>
          <h3 className={x.groupHead}>{g === NO_LR ? "No likelihood ratio" : `Reference population: ${g}`}</h3>
          <DataTable
            caption={g === NO_LR ? "Pairs without a likelihood ratio" : `Pairs read against ${g}`}
            hideCaption
            columns={cols}
            rows={pairs}
            rowKey={pairId}
            activeKey={selected ? pairId(selected) : null}
            onActiveChange={(_, p) => p && onSelect(p)}
            onOpen={(p) => onSelect(p)}
            rowLabel={(p) => `${p.questioned} against ${p.candidate}`}
            rowAttrs={(p) => ({ "data-pair": p.candidate })}
          />
        </div>
      ))}
      {ordered.length > shown.length && (
        <div className={x.more}>
          <Button small onClick={() => setAll(true)}>
            Show all {ordered.length}
          </Button>
        </div>
      )}
      <p className={x.legend}>Each pair is read against its own reference population. Uncalibrated similarity is not a probability.</p>
    </Panel>
  );
}

/** Matrix cell colour: data colours from the tokens, intensity from |log10 LR| or similarity. */
function fill(p: CrossPair, mode: "lr" | "similarity", lo: number, hi: number): React.CSSProperties {
  if (mode === "similarity") {
    const t = p.similarity == null || hi === lo ? 0 : (p.similarity - lo) / (hi - lo);
    return { background: `color-mix(in srgb, var(--text) ${Math.round(6 + 80 * t)}%, var(--surface))` };
  }
  const st = lrState(p);
  if (st.kind === "unavailable") return { background: "transparent", boxShadow: "inset 0 0 0 1px var(--line-strong)" };
  const a = Math.min(1, Math.abs(st.log10) / 4);
  if (st.kind === "same") return { background: `color-mix(in srgb, var(--accent) ${Math.round(30 + 70 * a)}%, var(--surface))` };
  if (st.kind === "different") return { background: `color-mix(in srgb, var(--warn) ${Math.round(15 + 45 * a)}%, var(--surface))` };
  return { background: "var(--surface-sunken)", boxShadow: "inset 0 0 0 1px var(--line)" };
}

export function Matrix({ result, sameFile, bench, selected, onSelect }: { result: CrossCompareResponse; sameFile: boolean } & Sel) {
  void bench;
  const byKey = useMemo(() => new Map(result.pairs.map((p) => [pairId(p), p])), [result]);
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
  const cell = Math.max(14, Math.min(40, Math.floor(620 / Math.max(cols.length, 1))));
  const modes = hasLr
    ? ([
        ["lr", "Likelihood ratio"],
        ["similarity", "Uncalibrated similarity"],
      ] as const)
    : ([["similarity", "Uncalibrated similarity"]] as const);

  return (
    <Panel title="Exploratory · All against all" titleId="mx-h" meta={summary(result)} flush>
      <MixedNote pops={pops} />
      <div className={x.mxTools}>
        <Segmented label="Colour cells by" options={modes} value={mode} onChange={setMode} />
        <span className={x.muted}>Rows: questioned accounts. Columns: accounts compared against. Both in file order. Select a square to inspect the pair.</span>
      </div>
      <div className={x.mxScroll}>
        <table className={x.mx} style={{ ["--cell" as string]: `${cell}px` }} aria-label="Pairs, all against all (exploratory)">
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
                  if (!p) return <td key={c}><span className={sameFile && r === c ? x.self : x.empty} aria-label={sameFile && r === c ? "same account" : "not compared"} /></td>;
                  const on = !!selected && pairId(selected) === pairKey(r, c);
                  const line = lrLine(lrState(p));
                  return (
                    <td key={c}>
                      <button
                        type="button"
                        className={`${x.cellBtn} ${on ? x.on : ""}`}
                        style={fill(p, mode, lo, hi)}
                        onClick={() => onSelect(p)}
                        aria-pressed={on}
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
      <p className={x.legend}>
        {mode === "lr" ? (
          <>
            <span className={x.lrKey}>
              <i style={{ background: "color-mix(in srgb, var(--accent) 90%, var(--surface))" }} /> favours the same writer (darker = stronger)
            </span>
            <span className={x.lrKey}>
              <i style={{ background: "color-mix(in srgb, var(--warn) 45%, var(--surface))" }} /> favours a different writer
            </span>
            <span className={x.lrKey}>
              <i style={{ background: "var(--surface-sunken)" }} /> favours neither
            </span>
            <span className={x.lrKey}>
              <i /> no likelihood ratio
            </span>
          </>
        ) : (
          <span className={x.lrKey}>
            <i style={{ background: "color-mix(in srgb, var(--text) 50%, var(--surface))" }} /> uncalibrated similarity, {lo.toFixed(2)} to {hi.toFixed(2)} (not a probability)
          </span>
        )}
      </p>
    </Panel>
  );
}

/** One screened pair (inspector). */
export function PairDetail({ sel, bench }: { sel: CrossPair; bench: (p: CrossPair) => string }) {
  const st = lrState(sel);
  const caution = st.kind !== "unavailable" && sel.abstention_reason && !DECISION_ONLY.has(sel.abstention_reason) ? reasonText(sel.abstention_reason) : null;
  return (
    <div data-testid="cross-pair">
      <InspectorSection title="Reading">
        {st.kind === "unavailable" ? (
          <p>
            No likelihood ratio for this pair.{st.reason && <span className={x.muted}> Why: {st.reason}</span>}
          </p>
        ) : (
          <p>{enfsiSentence(st.kind === "neutral" ? "no" : st.band, st.log10 >= 0, st.population)}</p>
        )}
        {caution && <p className={x.muted}>Caution: {caution}</p>}
        <Facts
          className={x.facts}
          items={[
            ["Likelihood ratio", <Ratio key="r" st={st} />],
            [
              "Uncalibrated similarity",
              <span key="s">
                {sel.similarity == null ? "none" : sel.similarity.toFixed(2)} <span className={x.muted}>not a probability</span>
              </span>,
            ],
            ["Messages", `${sel.n_questioned} / ${sel.n_candidate}`],
          ]}
        />
        {st.kind !== "unavailable" && <p className={x.muted}>Reference population: {st.population}.</p>}
      </InspectorSection>
      <InspectorSection title="Next">
        <p className={x.muted}>Exploratory screening: weighs this pair’s writing only, not a finding. Compare opens a draft with the screening recorded, for you to confirm.</p>
        <ButtonLink small variant="primary" icon="compare" href={bench(sel)}>
          Open as Compare draft
        </ButtonLink>
      </InspectorSection>
    </div>
  );
}
