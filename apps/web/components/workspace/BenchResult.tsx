"use client";

// The bench's result, right under Compare: verdict, evidence scale, how reliable results like this
// are (from validation on other people, never from this case), and the readable habits.
import Link from "next/link";
import type { ReportResponse } from "@/lib/api/types";
import { CELL_AXIS, CELL_SHORTFALL, STRENGTH_BANDS, VERBAL_SCALE_SOURCE } from "@/lib/semantics";
import { REASON_TEXT, lrSentence, strength } from "./WorkspaceReport";
import b from "./ComparisonBench.module.css";

type Rep = ReportResponse["report"];
type Validation = NonNullable<Rep["case_validation"]>;

export const VERDICT: Record<string, string> = {
  SUPPORTS: "Supports",
  INCONSISTENT: "Inconsistent",
  INCONCLUSIVE: "Inconclusive",
};
const KIND: Partial<Record<string, string>> = {
  forum: "forum-style posts",
  irc: "group chat",
  email: "business email",
  email_technical: "technical email",
  sms: "text messages",
};
const POPULATION: Partial<Record<string, string>> = {
  forum: "forum writers on Reddit",
  irc: "Ubuntu IRC chat users",
  email: "Enron email writers",
  email_technical: "Apache mailing-list writers",
  sms: "NUS SMS texters",
};
const OUTCOMES = [
  ["supports", "Supports", b.segS],
  ["inconclusive", "Inconclusive", b.segN],
  ["inconsistent", "Inconsistent", b.segX],
] as const;
const SPAN = 6; // the scale runs from -6 to +6 (log10 likelihood ratio)

const pct = (v: number | null | undefined) => (v == null ? "unavailable" : `${Math.round(v * 1000) / 10} in 100`);

/** Evidence scale: where this case's likelihood ratio sits, with the verbal strength bands. */
function EvidenceScale({ lr }: { lr: number }) {
  const pos = (v: number) => `${((Math.max(-SPAN, Math.min(SPAN, v)) + SPAN) / (2 * SPAN)) * 100}%`;
  const ratio = Math.pow(10, Math.abs(lr));
  const times = ratio >= 100 ? Math.round(ratio).toLocaleString("en-GB") : ratio.toFixed(1);
  return (
    <figure className={b.fig}>
      <figcaption className={b.figTitle}>Strength of the evidence</figcaption>
      <div
        className={b.scale}
        role="img"
        aria-label={`Likelihood ratio about ${times} to 1 ${lr >= 0 ? "for the same writer" : "for different writers"}`}
      >
        {[-4, -3, -2, -1, -Math.log10(2), Math.log10(2), 1, 2, 3, 4].map((t) => (
          <span key={t} className={b.tick} style={{ left: pos(t) }} />
        ))}
        <span className={b.mid} style={{ left: pos(0) }} />
        <span className={b.marker} style={{ left: pos(lr) }}>
          <span className={b.markerLabel}>{times}×</span>
        </span>
      </div>
      <div className={b.scaleAxis}>
        <span>Favours different writers</span>
        <span>No information</span>
        <span>Favours the same writer</span>
      </div>
      <p className={b.figNote}>
        Ticks mark the strength bands ({STRENGTH_BANDS.join(", ")}) on each side, from {VERBAL_SCALE_SOURCE}; below 2
        to 1 there is no support either way. Log scale.
      </p>
    </figure>
  );
}

/** How validation pairs with this amount of writing came out, same writer vs different writers. */
function TestOutcomes({ cv, decision }: { cv: Validation; decision: Rep["decision"] }) {
  const rows = [
    ["Same writer", cv.same_author],
    ["Different writers", cv.different_author],
  ] as const;
  return (
    <figure className={b.fig}>
      <figcaption className={b.figTitle}>Outcomes in those tests</figcaption>
      {rows.map(([label, o]) => (
        <div key={label} className={b.outRow}>
          <span className={b.outLabel}>
            {label}
            <span className={b.outN}>{o.n_authors} people</span>
          </span>
          <span className={b.stack} role="img" aria-label={OUTCOMES.map(([k, l]) => `${l} ${pct(o[k].value)}`).join(", ")}>
            {OUTCOMES.map(([k, l, cls]) => {
              const v = (o[k].value ?? 0) * 100;
              if (v <= 0) return null;
              return (
                <span
                  key={k}
                  className={`${b.seg} ${cls} ${decision.toLowerCase() === k ? b.segThis : ""}`}
                  style={{ width: `${v}%` }}
                  title={`${l}: ${pct(o[k].value)}`}
                >
                  {v >= 12 ? `${Math.round(v)}` : ""}
                </span>
              );
            })}
          </span>
        </div>
      ))}
      <div className={b.key}>
        {OUTCOMES.map(([k, l, cls]) => (
          <span key={k}>
            <i className={`${b.keyDot} ${cls}`} />
            {l}
          </span>
        ))}
      </div>
      <p className={b.figNote}>
        Per 100 test pairs with {cv.condition_known_messages} known and {cv.condition_questioned_messages} questioned
        messages, on people the tool had not seen. Outlined: this case’s answer.
      </p>
    </figure>
  );
}

/** Readable habits: where each side sits among the calibration writers (percentile). */
function Habits({ rep, q, k }: { rep: Rep; q: string; k: string }) {
  const feats = rep.style_features?.features ?? [];
  if (!feats.length) return null;
  const dot = (p: number) => ({ left: `calc(7px + ${p} * (100% - 14px) / 100)` });
  return (
    <figure className={b.fig}>
      <figcaption className={b.figTitle}>Writing habits compared with everyone</figcaption>
      <ul className={b.habits}>
        {feats.map((f) => (
          <li key={f.name}>
            <span className={b.habitLabel}>
              {f.label}
              {f.shared_unusual && <span className={b.shared}>shared and unusual</span>}
            </span>
            <span className={b.habitTrack}>
              <span className={b.habitMid} />
              <span
                className={`${b.habitDot} ${b.dotK}`}
                style={dot(f.percentile_known)}
                title={`${k}: percentile ${Math.round(f.percentile_known)}`}
              />
              <span
                className={`${b.habitDot} ${b.dotQ}`}
                style={dot(f.percentile_questioned)}
                title={`${q}: percentile ${Math.round(f.percentile_questioned)}`}
              />
            </span>
          </li>
        ))}
      </ul>
      <div className={b.key}>
        <span>
          <i className={`${b.keyDot} ${b.dotQ}`} />
          {q}
        </span>
        <span>
          <i className={`${b.keyDot} ${b.dotK}`} />
          {k}
        </span>
        <span className={b.axisNote}>left: rarer than most writers · right: more than most</span>
      </div>
      <p className={b.figNote}>
        Each habit is weak evidence on its own; these illustrate the result and are not how it was reached.
      </p>
    </figure>
  );
}

function lead(rep: Rep, q: string, k: string): string {
  switch (rep.decision) {
    case "SUPPORTS":
      return `The writing of ${q} is consistent with ${k}.`;
    case "INCONSISTENT":
      return `The writing of ${q} differs from ${k}’s more than one person’s usually does.`;
    case "INCONCLUSIVE":
      return REASON_TEXT[rep.abstention_reason ?? ""] ?? "The evidence doesn’t point clearly either way.";
  }
}

function Reliability({ cv, decision }: { cv: Validation; decision: Rep["decision"] }) {
  return (
    <section className={b.reliability} aria-labelledby="rel-h">
      <h3 id="rel-h">How reliable results like this are</h3>
      <p className={b.relNote}>From tests on other people with the same amount of writing, not from this case.</p>
      <div className={b.relGrid}>
        <dl className={b.relFacts}>
          <div>
            <dt>Real matches found</dt>
            <dd>{pct(cv.same_author.supports.value)}</dd>
          </div>
          <div>
            <dt>Different people wrongly matched</dt>
            <dd>{pct(cv.different_author.supports.value)}</dd>
          </div>
        </dl>
        <TestOutcomes cv={cv} decision={decision} />
      </div>
    </section>
  );
}

type Cell = NonNullable<Rep["mismatch_conditions"]>[number];

/** One line per condition the case falls in that validation did not cover (R7). */
function NotValidated({ cells }: { cells: Cell[] }) {
  const open = cells.filter((c) => c.status !== "validated");
  if (!open.length) return null;
  return (
    <ul className={b.small} data-testid="bench-conditions">
      {open.map((c) => {
        const what = c.axis === "register" ? CELL_AXIS.register : `${CELL_AXIS[c.axis] ?? c.axis} ${c.cell}`;
        const why = c.status === "no_data" ? "no data" : c.reasons.map((x) => CELL_SHORTFALL[x] ?? x).join("; ");
        return (
          <li key={`${c.axis}-${c.cell}`}>
            Not validated for this condition: {what} ({why}).
          </li>
        );
      })}
    </ul>
  );
}

const fmt = (v: number) => `${v < 0 ? "−" : ""}${Math.abs(v).toFixed(2)}`;

/** This case: evidence scale, strength (ENFSI; at the bound when the LR is beyond the range the
 * validation data support), that range, and the sizes compared. */
function ThisCase({ rep }: { rep: Rep }) {
  const cv = rep.case_validation;
  const lr = rep.log10_likelihood_ratio;
  const bounds = rep.log10_lr_bounds ?? null;
  const outside = lr != null && bounds != null && (lr > bounds.upper || lr < bounds.lower);
  return (
    <div className={b.thisCase}>
      {lr != null && <EvidenceScale lr={lr} />}
      <dl className={b.caseFacts}>
        {lr != null && (
          <>
            <div>
              <dt>Strength</dt>
              <dd>{strength(lr, bounds)}</dd>
            </div>
            <div>
              <dt>Supported range</dt>
              <dd data-testid="bench-bound">
                {bounds ? `log10 LR ${fmt(bounds.lower)} to ${fmt(bounds.upper)}` : "unavailable"}
                {outside ? " (strength stated at the bound)" : ""}
              </dd>
            </div>
          </>
        )}
        {cv && (
          <div>
            <dt>Messages compared</dt>
            <dd>
              {cv.case_known_messages} known, {cv.case_questioned_messages} questioned
            </dd>
          </div>
        )}
      </dl>
    </div>
  );
}

/** A finished comparison. `others`: earlier results this session for the same questioned side. */
export function BenchResult({
  job,
  rep,
  labels: { q, k },
  pooledKnown,
  others,
}: {
  job: string;
  rep: Rep;
  labels: { q: string; k: string };
  pooledKnown: boolean;
  others: { known: string; decision: string }[];
}) {
  const cv = rep.case_validation;
  const lr = rep.log10_likelihood_ratio;
  return (
    <>
      <div className={b.verdictRow}>
        <span className={`${b.verdict} ${b[`v${rep.decision}`]}`}>{VERDICT[rep.decision]}</span>
        <p className={b.lead}>{lead(rep, q, k)}</p>
      </div>
      <ThisCase rep={rep} />
      {lr != null && <p className={b.small}>{lrSentence(lr)}</p>}
      <NotValidated cells={rep.mismatch_conditions ?? []} />
      {cv && <Reliability cv={cv} decision={rep.decision} />}
      <Habits rep={rep} q={q} k={k} />
      {cv && (
        <p className={b.small}>
          Read as {KIND[cv.writing_register] ?? cv.writing_register.replaceAll("_", " ")}, and tested against{" "}
          {POPULATION[cv.writing_register] ?? "its calibration writers"}. Test figures are for this amount of writing (
          {cv.condition_known_messages} known, {cv.condition_questioned_messages} questioned).
          {pooledKnown && " Known side pools the accounts you linked (your assumption)."}
        </p>
      )}
      {others.length > 0 && (
        <p className={b.small}>
          Also compared in this session for {q}:{" "}
          {others.map((r) => `${r.known} (${VERDICT[r.decision] ?? r.decision})`).join(", ")}. Comparisons are never
          ranked against each other.
        </p>
      )}
      <Link className={b.full} href={`/report/${encodeURIComponent(job)}`}>
        Full report →
      </Link>
    </>
  );
}
