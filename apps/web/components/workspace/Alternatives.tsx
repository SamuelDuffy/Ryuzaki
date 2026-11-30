"use client";

import { suggestAlternatives, type CaseFile, type SideRef, type WsRules } from "@/lib/demo/caseWorkspace";
import s from "./workspace.module.css";

/** When the chosen pair fails a check: up to 3 accounts that would pass on the blocked side.
 *  The rules are deterministic (`suggestAlternatives`); choosing one is the examiner's call. */
export function Alternatives({
  known,
  questioned,
  files,
  rules,
  onPick,
}: {
  known: SideRef | null;
  questioned: SideRef | null;
  files: CaseFile[];
  rules: WsRules;
  onPick: (side: "known" | "questioned", ref: SideRef) => void;
}) {
  const alt = suggestAlternatives(known, questioned, files, rules);
  if (!alt) return null;
  const intro =
    alt.side === "known"
      ? "Known writing that would pass these checks. Use one only if you know the candidate wrote it:"
      : "No known writing in this case would pass with this questioned writing. Questioned writing that would pass with this known writing (this changes the question):";
  return (
    <li className={`${s.check} ${s.alternatives}`} data-testid="alternatives">
      <span id="alternatives-title">{intro}</span>
      <ul aria-labelledby="alternatives-title" className={s.alternativesList}>
        {alt.options.map((o) => (
          <li key={`${o.ref.fileId}/${o.ref.account}`}>
            <button
              type="button"
              className={s.inlineAction}
              aria-label={`Use ${o.account.name} in ${o.file.id} as ${alt.side} writing`}
              onClick={() => {
                onPick(alt.side, o.ref);
                // The suggestions go away once the pair passes; keep focus on the next step.
                requestAnimationFrame(() => document.getElementById("compare-button")?.focus());
              }}
            >
              {o.account.name}
            </button>{" "}
            <span className={s.factNote}>
              in {o.file.id}, {o.file.name}, {o.account.messages.toLocaleString("en-GB")} messages
            </span>
          </li>
        ))}
      </ul>
    </li>
  );
}
