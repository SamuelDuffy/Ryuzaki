"use client";

// Per-comparison options for the chosen pair: pooling linked accounts into a side (F6b) and
// declaring both sides technical email (W6). Both are opt-in, keyed to the accounts they were
// ticked for, and cleared whenever the pair changes, so they never carry over to another comparison.
// Then the evidence checks of the pair (T07), reviewed before Compare.
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { EvidenceIssue, EvidenceQuality, EvidenceReviewIn, PairInput } from "@/lib/api/types";
import { BASIS_TEXT, refKey, type AccountRef, type AliasLink } from "@/lib/aliases";
import { TECHNICAL_EMAIL, canDeclareTechnical, type Ctx, type Pair } from "@/lib/caseWorkspace";
import { linkedAccounts, poolProblem, type PooledRef } from "@/lib/pooling";
import { Icon } from "@/components/ui";
import ds from "./evidenceChecks.module.css";
import s from "./workspace.module.css";

type Side = "known" | "questioned";
const SIDES = ["known", "questioned"] as const;
const other = (side: Side): Side => (side === "known" ? "questioned" : "known");

export function usePairOptions(
  pair: Pair,
  ctx: Ctx,
  links: AliasLink[],
  /** Why an account's file can't be sent, or null when it can. */
  unsendable: (ref: AccountRef) => string | null,
) {
  const keyOf = (side: Side) => {
    const ref = pair[side];
    return ref ? refKey(ref) : null;
  };
  const pairKey = pair.known && pair.questioned ? `${keyOf("known")}|${keyOf("questioned")}` : null;
  const [technicalFor, setTechnicalFor] = useState<string | null>(null);
  useEffect(() => setTechnicalFor(null), [pairKey]);
  const canTechnical = canDeclareTechnical(pair, ctx);

  const [poolFor, setPoolFor] = useState<Record<Side, string | null>>({ known: null, questioned: null });
  const knownKey = keyOf("known");
  const questionedKey = keyOf("questioned");
  useEffect(() => setPoolFor((p) => (p.known === null ? p : { ...p, known: null })), [knownKey]);
  useEffect(() => setPoolFor((p) => (p.questioned === null ? p : { ...p, questioned: null })), [questionedKey]);

  const linkedTo = { known: linkedAccounts(links, pair.known), questioned: linkedAccounts(links, pair.questioned) };
  const pooling = { known: !!knownKey && poolFor.known === knownKey, questioned: !!questionedKey && poolFor.questioned === questionedKey };
  const pooled = { known: pooling.known ? linkedTo.known : [], questioned: pooling.questioned ? linkedTo.questioned : [] };
  const problemFor = (side: Side) =>
    pooling[side] ? poolProblem(side, pooled[side], { account: pair[other(side)], pooled: pooled[other(side)] }, unsendable) : null;
  const problems = { known: problemFor("known"), questioned: problemFor("questioned") };

  return {
    technical: canTechnical && technicalFor !== null && technicalFor === pairKey,
    canTechnical: canTechnical && pairKey !== null,
    setTechnical: (on: boolean) => setTechnicalFor(on ? pairKey : null),
    linkedTo,
    pooling,
    setPooling: (side: Side, on: boolean) => setPoolFor((p) => ({ ...p, [side]: on ? keyOf(side) : null })),
    pooled,
    problems,
    blocked: !!(problems.known || problems.questioned),
  };
}

export type PairOptionsState = ReturnType<typeof usePairOptions>;

function PoolOption({
  side,
  account,
  linked,
  o,
  onStatus,
}: {
  side: Side;
  account: AccountRef;
  linked: PooledRef[];
  o: PairOptionsState;
  onStatus: (text: string) => void;
}) {
  const names = linked
    .map((p) => `${p.ref.account} in ${p.ref.fileId} (${p.basis ? `basis: ${BASIS_TEXT[p.basis]}` : "basis not recorded"})`)
    .join("; ");
  const problem = o.problems[side];
  return (
    <div className={s.linkPool} data-testid={`pool-${side}`}>
      <label className={s.linkPoolLabel}>
        <input
          type="checkbox"
          checked={o.pooling[side]}
          aria-describedby={`pool-${side}-note`}
          onChange={(e) => {
            const on = e.target.checked;
            o.setPooling(side, on);
            onStatus(on ? `Linked accounts will be included in the ${side} writing.` : `Only ${account.account} will be used as ${side} writing.`);
          }}
        />
        <span>
          <span className={s.linkPoolSide}>{side === "known" ? "Known writing" : "Questioned writing"}:</span> Include
          linked accounts (your assumption)
        </span>
      </label>
      <p id={`pool-${side}-note`} className={s.linkPoolNote}>
        Adds {names} to {account.account} as one sample. Ryuzaki treats them as one person only because you linked them;
        it doesn’t check that they are.{" "}
        {linked.some((p) => p.basis === null || p.basis === "account_names")
          ? "A link based only on similar names, or with no recorded basis, is a lead, not a reason to treat accounts as one person. "
          : ""}
        Pooled samples are not validated: the score was calibrated on single accounts, so a pooled side is outside its
        calibrated conditions, however many messages it adds. Off by default for each comparison.
      </p>
      {problem && (
        <p className={s.linkPoolProblem} role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}

function TechnicalOption({ o, minQuestioned, onStatus }: { o: PairOptionsState; minQuestioned: number | undefined; onStatus: (text: string) => void }) {
  return (
    <div className={s.linkPool} data-testid="declare-technical">
      <label className={s.linkPoolLabel}>
        <input
          type="checkbox"
          checked={o.technical}
          aria-describedby="declare-technical-note"
          onChange={(e) => {
            const on = e.target.checked;
            o.setTechnical(on);
            onStatus(on ? "Both sides declared as technical email." : "Both sides treated as ordinary email.");
          }}
        />
        <span>
          Both sides are {TECHNICAL_EMAIL.label.toLowerCase()} ({TECHNICAL_EMAIL.examples}), stated by you
        </span>
      </label>
      <p id="declare-technical-note" className={s.linkPoolNote}>
        Uses its own calibration. {TECHNICAL_EMAIL.calibration} It needs at least {minQuestioned} questioned messages for a
        conclusion. Ryuzaki can’t detect this kind of writing by itself, so it relies on your statement, and the report
        records it.
      </p>
    </div>
  );
}

/** The pooling options for each chosen side with linked accounts, then the technical-email option. */
export function PairOptions({
  pair,
  o,
  minTechnical,
  onStatus,
}: {
  pair: Pair;
  o: PairOptionsState;
  minTechnical: number | undefined;
  onStatus: (text: string) => void;
}) {
  return (
    <>
      {SIDES.map((side) => {
        const account = pair[side];
        if (!account || !o.linkedTo[side].length) return null;
        return <PoolOption key={side} side={side} account={account} linked={o.linkedTo[side]} o={o} onStatus={onStatus} />;
      })}
      {o.canTechnical && <TechnicalOption o={o} minQuestioned={minTechnical} onStatus={onStatus} />}
    </>
  );
}

// T07: evidence-quality checks of the chosen pair, before Compare. The API reads exactly what
// Compare would score (same files, accounts, mappings and pooled accounts) and answers with
// counts and fixed sentences, never message text. Issues that need review must be ticked as
// reviewed; the review is sent with the comparison and recorded in its report. Two sides that
// are largely the same text can't be compared here at all.

export type EvidenceState = { kind: "running" } | { kind: "done"; value: EvidenceQuality } | { kind: "unavailable" };

export function useEvidenceChecks(key: string | null, build: () => PairInput | null) {
  const [state, setState] = useState<EvidenceState | null>(null);
  const [reviewedSha, setReviewedSha] = useState<string | null>(null);
  useEffect(() => {
    // Other inputs: the earlier checks and their review no longer apply.
    setReviewedSha(null);
    const input = key ? build() : null;
    if (!input) {
      setState(null);
      return;
    }
    let stop = false;
    setState({ kind: "running" });
    api
      .evidenceChecks(input)
      .then((value) => !stop && setState({ kind: "done", value }))
      .catch(() => !stop && setState({ kind: "unavailable" }));
    return () => {
      stop = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` names everything `build` reads
  }, [key]);
  const value = state?.kind === "done" ? state.value : null;
  const notComparable = !!value?.issues.some((i) => i.effect === "not_comparable");
  const needsReview = value?.status === "review";
  const reviewed = !!value && reviewedSha === value.checks_sha256;
  return {
    state,
    notComparable,
    needsReview,
    reviewed,
    setReviewed: (on: boolean) => setReviewedSha(on && value ? value.checks_sha256 : null),
    /** Compare waits for the checks, then for the review they need. Checks that could not run
     *  don't block: the service records its own checks with the comparison, as not reviewed. */
    blocked: state?.kind === "running" || notComparable || (needsReview && !reviewed),
    /** What Compare sends: the checks shown, and every issue in them as seen by the examiner. */
    review: (): EvidenceReviewIn | undefined =>
      value && !notComparable && (!needsReview || reviewed)
        ? { checks_sha256: value.checks_sha256, reviewed: value.issues.map((i) => i.code) }
        : undefined,
  };
}

export type EvidenceChecksState = ReturnType<typeof useEvidenceChecks>;

/** Why Compare is off while the checks hold it. */
export function evidenceBlockText(e: EvidenceChecksState): string {
  if (e.state?.kind === "running") return "Checking the evidence…";
  if (e.notComparable) return "The two sides are largely the same text.";
  return "Review the evidence checks above to compare.";
}

/** The design-system look (Compare) or the older /workspace one. */
type Look = "ds" | "workspace";
const css = (look: Look) => (look === "ds" ? ds : s);

function IssueItem({ issue, look }: { issue: EvidenceIssue; look: Look }) {
  const review = issue.severity === "review";
  const c = css(look);
  return (
    <li className={review ? c.check : `${c.check} ${c.checkMuted}`} data-testid={`evidence-${issue.code}`}>
      {look === "ds" ? (
        <span className={ds.icon} data-tone={review ? "review" : "note"} aria-hidden="true">
          <Icon name={review ? "warning" : "info"} size={14} />
        </span>
      ) : (
        <span className={s[review ? "dot_problem" : "dot_todo"]} aria-hidden="true" />
      )}
      <span>
        <span className={c.srOnly}>{review ? "Needs review: " : "Note: "}</span>
        {issue.message}
        <details className={c.more}>
          <summary>How this affects the result</summary>
          <p>{issue.effect_text}</p>
        </details>
      </span>
    </li>
  );
}

export const NO_ISSUES = "Evidence checks: no shared, repeated, thin or undated material found.";

export function EvidenceIssueList({ issues, look = "workspace" }: { issues: EvidenceIssue[]; look?: Look }) {
  return (
    <ul className={css(look).checks} aria-label="Evidence checks">
      {issues.map((i) => (
        <IssueItem key={`${i.code}:${i.side}`} issue={i} look={look} />
      ))}
    </ul>
  );
}

/** The evidence checks of the chosen pair, with the review they need. */
export function EvidenceChecks({ e, onStatus, look = "workspace" }: { e: EvidenceChecksState; onStatus: (text: string) => void; look?: Look }) {
  const s = css(look);
  const st = e.state;
  if (!st) return null;
  if (st.kind !== "done")
    return (
      <p className={s.linkPoolNote} data-testid="evidence-checks" aria-live="polite">
        {st.kind === "running"
          ? "Checking the evidence…"
          : "Evidence checks could not run here; the service records its own with the comparison."}
      </p>
    );
  const q = st.value;
  if (!q.issues.length)
    return (
      <p className={s.linkPoolNote} data-testid="evidence-checks">
        {NO_ISSUES} {q.limits}
      </p>
    );
  return (
    <div className={s.linkPool} data-testid="evidence-checks">
      <EvidenceIssueList issues={q.issues} look={look} />
      {e.notComparable ? (
        <p className={s.linkPoolProblem} role="alert">
          The two sides are largely the same text, so Compare is off for this pair.
        </p>
      ) : (
        e.needsReview && (
          <label className={s.linkPoolLabel}>
            <input
              type="checkbox"
              checked={e.reviewed}
              aria-describedby="evidence-review-note"
              onChange={(ev) => {
                e.setReviewed(ev.target.checked);
                onStatus(ev.target.checked ? "Evidence issues marked as reviewed." : "Evidence issues not reviewed.");
              }}
            />
            <span>I have reviewed these evidence issues</span>
          </label>
        )
      )}
      <p id="evidence-review-note" className={s.linkPoolNote}>
        Your review is recorded with the comparison. {q.limits}
      </p>
    </div>
  );
}
