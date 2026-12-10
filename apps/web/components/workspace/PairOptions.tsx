"use client";

// Per-comparison options for the chosen pair: pooling linked accounts into a side (F6b) and
// declaring both sides technical email (W6). Both are opt-in, keyed to the accounts they were
// ticked for, and cleared whenever the pair changes, so they never carry over to another comparison.
import { useEffect, useState } from "react";
import { BASIS_TEXT, refKey, type AccountRef, type AliasLink } from "@/lib/aliases";
import { TECHNICAL_EMAIL, canDeclareTechnical, type Ctx, type Pair } from "@/lib/caseWorkspace";
import { linkedAccounts, poolProblem, type PooledRef } from "@/lib/pooling";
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
