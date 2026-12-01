"use client";

import { useEffect, useRef, useState } from "react";
import type { ApiClient } from "@/lib/api/client";
import type { AlternativesPhrasingRequest, AlternativesPhrasingResponse } from "@/lib/api/types";
import { suggestAlternatives, type CaseFile, type SideRef, type WsRules } from "@/lib/demo/caseWorkspace";
import s from "./workspace.module.css";

export const ALTERNATIVES_WORDED =
  "Ordered and reworded by the local assistant. The suggestions themselves come from fixed checks.";

/**
 * Assistant wording for the alternatives' lines (A5). Asks POST /v1/alternatives-phrasing once
 * per distinct set of lines; the API returns them unchanged unless the assistant's order and
 * wording pass its checks. Account names are never sent. Off, failing or demo: null, and the
 * fixed wording stays.
 */
function useAlternativesPhrasing(
  req: AlternativesPhrasingRequest | null,
  client: ApiClient,
): AlternativesPhrasingResponse | null {
  const key = req ? JSON.stringify(req) : "";
  const asked = useRef(new Set<string>());
  const [done, setDone] = useState<Record<string, AlternativesPhrasingResponse>>({});

  useEffect(() => {
    if (!key || asked.current.has(key)) return;
    asked.current.add(key);
    client
      .alternativesPhrasing(JSON.parse(key) as AlternativesPhrasingRequest)
      .then((res) => setDone((m) => ({ ...m, [key]: res })))
      .catch(() => undefined); // the fixed wording stands
  }, [key, client]);

  return key ? (done[key] ?? null) : null;
}

/** When the chosen pair fails a check: up to 3 accounts that would pass on the blocked side.
 *  The rules are deterministic (`suggestAlternatives`); choosing one is the examiner's call. */
export function Alternatives({
  known,
  questioned,
  files,
  rules,
  client,
  onPick,
}: {
  known: SideRef | null;
  questioned: SideRef | null;
  files: CaseFile[];
  rules: WsRules;
  client: ApiClient;
  onPick: (side: "known" | "questioned", ref: SideRef) => void;
}) {
  const alt = suggestAlternatives(known, questioned, files, rules);
  const lines = alt?.options.map((o, i) => {
    const n = o.account.messages.toLocaleString("en-GB");
    return {
      id: "abc"[i],
      text: `in ${o.file.id}, ${o.file.name}, ${n} messages`,
      keep: [o.file.id, o.file.name, n],
      option: o,
    };
  });
  const phrased = useAlternativesPhrasing(
    alt && lines ? { side: alt.side, options: lines.map(({ id, text, keep }) => ({ id, text, keep })) } : null,
    client,
  );
  if (!alt || !lines) return null;
  // Use the assistant's version only when it covers exactly the same alternatives.
  const byId = new Map(lines.map((l) => [l.id, l]));
  const worded =
    phrased?.phrasing === "assistant" &&
    phrased.options.length === lines.length &&
    new Set(phrased.options.map((p) => p.id)).size === lines.length &&
    phrased.options.every((p) => byId.has(p.id));
  const shown =
    worded && phrased
      ? phrased.options.flatMap((p) => {
          const l = byId.get(p.id);
          return l ? [{ ...l, text: p.text }] : [];
        })
      : lines;
  const intro =
    alt.side === "known"
      ? "Known writing that would pass these checks. Use one only if you know the candidate wrote it:"
      : "No known writing in this case would pass with this questioned writing. Questioned writing that would pass with this known writing (this changes the question):";
  return (
    <li className={`${s.check} ${s.alternatives}`} data-testid="alternatives">
      <span id="alternatives-title">{intro}</span>
      <ul aria-labelledby="alternatives-title" className={s.alternativesList}>
        {shown.map(({ option: o, text }) => (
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
            <span className={s.factNote}>{text}</span>
          </li>
        ))}
      </ul>
      {worded && (
        <span className={s.factNote} data-testid="alternatives-worded">
          {ALTERNATIVES_WORDED}
        </span>
      )}
    </li>
  );
}
