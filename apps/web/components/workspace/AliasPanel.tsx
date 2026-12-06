"use client";

import { useRef, useState, type RefObject } from "react";
import {
  BASIS_NOTE_MAX,
  BASIS_OPTIONS,
  BASIS_TEXT,
  linked,
  linkGroups,
  pairKey,
  refKey,
  sameRef,
  suggestAliases,
  type AccountRef,
  type AliasLink,
  type LinkBasis,
} from "@/lib/aliases";
import type { CaseFile } from "@/lib/demo/caseWorkspace";
import s from "./workspace.module.css";
import p from "./AgentPanel.module.css";
import l from "./AliasPanel.module.css";

/** Option values: exhibit id, a space, then the account name (exhibit ids never hold spaces). */
const SEP = " ";

function Account({ r, files, filled }: { r: AccountRef; files: CaseFile[]; filled: boolean }) {
  const f = files.find((x) => x.id === r.fileId);
  return (
    <span className={filled ? `${s.slot} ${s.slotFilled}` : s.slot}>
      <span className={s.slotRole}>Account</span>
      <span className={s.slotName}>{r.account}</span>
      <span className={s.slotWhere}>{f ? `in ${f.id}, ${f.name}` : `in ${r.fileId}`}</span>
    </span>
  );
}

const label = (r: AccountRef) => `${r.account} in ${r.fileId}`;

/** "Basis: case documents" under a linked pair; old links say the basis wasn't recorded. */
const basisLine = (k: AliasLink) =>
  !k.basis ? "Basis not recorded" : `Basis: ${BASIS_TEXT[k.basis]}${k.note ? ` (${k.note})` : ""}`;

type Basis = { basis: LinkBasis | ""; note: string };

/** Why a basis can't be used yet, or "" when it can. */
const basisProblem = (b: Basis) =>
  !b.basis ? "Choose what the link is based on." : b.basis === "other" && !b.note.trim() ? "Add a short note for Other." : "";

/** The basis select and note, as rows of the agent panel's label/field grid. */
function BasisFields({ id, value, onChange }: { id: string; value: Basis; onChange: (b: Basis) => void }) {
  const needNote = value.basis === "other" && !value.note.trim();
  return (
    <>
      <label className={p.label} htmlFor={`${id}-basis`}>
        Based on
      </label>
      <select
        id={`${id}-basis`}
        className={p.select}
        aria-required="true"
        value={value.basis}
        onChange={(e) => onChange({ ...value, basis: e.target.value as LinkBasis | "" })}
      >
        <option value="">Not chosen</option>
        {BASIS_OPTIONS.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      <label className={p.label} htmlFor={`${id}-note`}>
        Note
      </label>
      <input
        id={`${id}-note`}
        className={p.input}
        type="text"
        maxLength={BASIS_NOTE_MAX}
        autoComplete="off"
        aria-required={value.basis === "other"}
        aria-describedby={`${id}-note-hint`}
        value={value.note}
        onChange={(e) => onChange({ ...value, note: e.target.value })}
      />
      <span />
      <span id={`${id}-note-hint`} className={p.hint}>
        {needNote
          ? "Add a short note for Other."
          : `Optional, up to ${BASIS_NOTE_MAX} characters. Kept with the case, not in the audit trail.`}
      </span>
    </>
  );
}

/**
 * Linked accounts (F6) and name-based suggestions (A6). The examiner links two accounts they
 * believe are one person; a suggestion is only applied when they press Link. Links are a
 * recorded note on the case: a comparison uses one account per side unless the examiner ticks
 * "Include linked accounts" for that comparison (F6b, CaseWorkspace).
 */
export function AliasPanel({
  files,
  links,
  setLinks,
  known,
  questioned,
}: {
  files: CaseFile[];
  links: AliasLink[];
  setLinks: (next: AliasLink[]) => void;
  known: AccountRef | null;
  questioned: AccountRef | null;
}) {
  const [dismissed, setDismissed] = useState<Set<string>>(new Set());
  // Folded by default so the files sit near the top; warnings below stay visible when folded.
  const [open, setOpen] = useState(false);
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [manualBasis, setManualBasis] = useState<Basis>({ basis: "", note: "" });
  /** The suggestion being linked: its basis is asked for before the link is made. */
  const [confirming, setConfirming] = useState<{ key: string } & Basis | null>(null);
  const [status, setStatus] = useState("");
  const [revealedFor, setRevealedFor] = useState<string | null>(null);
  const linkedHeading = useRef<HTMLHeadingElement>(null);
  const panelHeading = useRef<HTMLHeadingElement>(null);

  const pool = files.map((f) => ({ id: f.id, name: f.name, accounts: [...f.accounts, ...(f.smallAccounts ?? [])] }));
  const exists = new Set(pool.flatMap((f) => f.accounts.map((a) => refKey({ fileId: f.id, account: a.name }))));
  const shown = links.filter((k) => exists.has(refKey(k.a)) && exists.has(refKey(k.b)));
  const allSuggestions = suggestAliases(pool, shown, dismissed);
  // Sequential unmasking: a name match involving the questioned account is held back until the
  // examiner asks for it, so it can't shape their view of the writing before they compare.
  const qKey = questioned ? refKey(questioned) : null;
  const touchesQuestioned = (g: { a: AccountRef; b: AccountRef }) =>
    !!questioned && (sameRef(g.a, questioned) || sameRef(g.b, questioned));
  const held = qKey !== null && revealedFor === qKey ? [] : allSuggestions.filter(touchesQuestioned);
  const suggestions = allSuggestions.filter((g) => !held.includes(g));
  const options = pool.flatMap((f) =>
    f.accounts.map((a) => ({ key: `${f.id}${SEP}${a.name}`, text: `${a.name} (in ${f.id}, ${f.name})` })),
  );
  const parse = (key: string): AccountRef | null => {
    const i = key.indexOf(SEP);
    return i < 0 ? null : { fileId: key.slice(0, i), account: key.slice(i + 1) };
  };
  const a = parse(first);
  const b = parse(second);
  const manualProblem =
    !a || !b
      ? ""
      : sameRef(a, b)
        ? "Choose two different accounts."
        : linked(shown, a, b)
          ? "These accounts are already linked."
          : "";
  // The note's own hint says when Other needs a note; this line asks for the basis itself.
  const manualBasisProblem = a && b && !manualProblem && !manualBasis.basis ? basisProblem(manualBasis) : "";

  const focusLater = (el: RefObject<HTMLHeadingElement | null>) =>
    requestAnimationFrame(() => (el.current ?? panelHeading.current)?.focus());

  const add = (x: AccountRef, y: AccountRef, source: AliasLink["source"], basis: Basis) => {
    if (!basis.basis) return;
    setLinks([...shown, { a: x, b: y, source, basis: basis.basis, note: basis.note.trim() || null }]);
    setConfirming(null);
    // Focus moves to the linked list, which says what was linked: no status line as well, so
    // it isn't announced twice.
    setStatus("");
    focusLater(linkedHeading);
  };

  const unlink = (k: AliasLink) => {
    setLinks(shown.filter((x) => x !== k));
    setStatus(`Unlinked ${label(k.a)} and ${label(k.b)}.`);
    focusLater(panelHeading);
  };

  // Linked groups that hold a chosen side: say plainly that only that account is compared.
  const groups = linkGroups(shown);
  const sideNote = (role: string, r: AccountRef | null) => {
    const g = r && groups.get(refKey(r));
    if (!r || g === undefined) return null;
    return `${role} uses only ${r.account}’s messages unless you tick “Include linked accounts” in the question.`;
  };
  const sideNotes = [sideNote("Questioned writing", questioned), sideNote("Known writing", known)].filter(Boolean);
  const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const summary =
    [shown.length > 0 && `${shown.length} linked`, suggestions.length > 0 && plural(suggestions.length, "suggestion"),
     held.length > 0 && `${held.length} held back`]
      .filter(Boolean)
      .join(" · ") || "None linked";
  const bothLinked = !!known && !!questioned && linked(shown, known, questioned);

  return (
    <section aria-labelledby="alias-title" className={p.panel}>
      <div className={p.head}>
        <h2 id="alias-title" ref={panelHeading} tabIndex={-1} className={`${s.questionLabel} ${l.heading}`}>
          Linked accounts
        </h2>
        <span className={l.summary}>
          <span className={s.rulesSource}>{summary}</span>
          <button
            type="button"
            className={s.secondary}
            aria-label="Linked accounts details"
            aria-expanded={open}
            aria-controls={open ? "alias-body" : undefined}
            onClick={() => {
              setOpen(!open);
              // Nothing stale is left to read once the details are folded away.
              if (open) setStatus("");
            }}
          >
            {open ? "Hide" : "Show"}
          </button>
        </span>
      </div>

      {bothLinked && (
        <div className={s.problem}>
          <p>
            You linked the questioned and known accounts as one person. Comparing them tests that
            link, so keep it in mind when you read the result.
          </p>
        </div>
      )}
      {sideNotes.length > 0 && (
        <ul className={l.notes}>
          {sideNotes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}

      {open && (
      <div id="alias-body" className={l.body}>
      <p className={p.resultText}>
        Link accounts you believe are one person, such as a nickname and an email address. Links are
        kept with the case as your record. A comparison uses one account on each side unless you
        tick “Include linked accounts” for it. Suggestions use account names only, never messages.
      </p>
      {shown.length > 0 && (
        <div className={l.group}>
          <h3 ref={linkedHeading} tabIndex={-1} className={`${s.h3} ${l.heading}`}>
            Treated as one person (your assumption)
          </h3>
          <ul className={l.list}>
            {shown.map((k) => (
              <li key={pairKey(k.a, k.b)} className={`${p.result} ${p.plain}`}>
                <p className={p.sides}>
                  <Account r={k.a} files={files} filled />
                  <Account r={k.b} files={files} filled />
                </p>
                <p className={p.hint}>{basisLine(k)}</p>
                <div className={l.foot}>
                  <span className={p.hint}>
                    {k.source === "suggestion" ? "Linked by you from a name suggestion" : "Linked by you"}
                  </span>
                  <button
                    type="button"
                    className={s.secondary}
                    aria-label={`Unlink ${label(k.a)} and ${label(k.b)}`}
                    onClick={() => unlink(k)}
                  >
                    Unlink
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}

      {(suggestions.length > 0 || held.length > 0) && (
        <div className={l.group}>
          <h3 className={s.h3}>Suggestions from account names</h3>
          <p className={p.hint}>
            Similar names are only a lead: different people can pick similar names. Nothing is
            linked until you press Link and confirm what the link is based on.
          </p>
          {held.length > 0 && (
            <p className={p.hint}>
              {held.length === 1 ? "1 suggestion involves" : `${held.length} suggestions involve`} the
              questioned account. {held.length === 1 ? "It is" : "They are"} held back so a name match
              doesn’t shape your view of the writing; look after you compare.{" "}
              <button
                type="button"
                className={s.inlineAction}
                onClick={() => setRevealedFor(qKey)}
              >
                Show anyway
              </button>
            </p>
          )}
          <ul className={l.list}>
            {suggestions.map((g) => {
              const key = pairKey(g.a, g.b);
              const pending = confirming?.key === key ? confirming : null;
              const fieldsId = `alias-s-${suggestions.indexOf(g)}`;
              return (
                <li key={key} className={`${p.result} ${p.proposal}`}>
                  <p className={p.sides}>
                    <Account r={g.a} files={files} filled={false} />
                    <Account r={g.b} files={files} filled={false} />
                  </p>
                  {pending && (
                    <>
                      <div
                        className={p.edit}
                        role="group"
                        aria-label={`Basis for linking ${label(g.a)} and ${label(g.b)}`}
                      >
                        <BasisFields id={fieldsId} value={pending} onChange={(v) => setConfirming({ key, ...v })} />
                      </div>
                      {!pending.basis && <p className={p.hint}>{basisProblem(pending)}</p>}
                    </>
                  )}
                  <div className={l.foot}>
                    <span className={p.hint}>{g.reason}</span>
                    <span className={s.actionButtons}>
                      {pending ? (
                        <>
                          <button
                            type="button"
                            className={s.secondary}
                            aria-label={`Cancel linking ${label(g.a)} and ${label(g.b)}`}
                            onClick={() => {
                              setConfirming(null);
                              requestAnimationFrame(() => document.getElementById(`${fieldsId}-link`)?.focus());
                            }}
                          >
                            Cancel
                          </button>
                          <button
                            type="button"
                            className={s.secondary}
                            aria-label={`Confirm link ${label(g.a)} and ${label(g.b)} as one person`}
                            disabled={!!basisProblem(pending)}
                            onClick={() => add(g.a, g.b, "suggestion", pending)}
                          >
                            Confirm link
                          </button>
                        </>
                      ) : (
                        <>
                          <button
                            type="button"
                            className={s.secondary}
                            aria-label={`Dismiss the suggestion ${label(g.a)} and ${label(g.b)}`}
                            onClick={() => {
                              setDismissed(new Set([...dismissed, pairKey(g.a, g.b)]));
                              setStatus(`Dismissed the suggestion ${label(g.a)} and ${label(g.b)}.`);
                              focusLater(panelHeading);
                            }}
                          >
                            Dismiss
                          </button>
                          <button
                            type="button"
                            id={`${fieldsId}-link`}
                            className={s.secondary}
                            aria-label={`Link ${label(g.a)} and ${label(g.b)} as one person`}
                            onClick={() => {
                              // Similar names are the likely basis, but the examiner still confirms it.
                              setConfirming({ key, basis: "account_names", note: "" });
                              requestAnimationFrame(() => document.getElementById(`${fieldsId}-basis`)?.focus());
                            }}
                          >
                            Link
                          </button>
                        </>
                      )}
                    </span>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      )}

      {options.length > 1 && (
        <div className={l.group}>
          <h3 className={s.h3}>Link two accounts yourself</h3>
          <div className={p.edit}>
            <label className={p.label} htmlFor="alias-first">
              First account
            </label>
            <select id="alias-first" className={p.select} value={first} onChange={(e) => setFirst(e.target.value)}>
              <option value="">Not chosen</option>
              {options.map((o) => (
                <option key={o.key} value={o.key}>
                  {o.text}
                </option>
              ))}
            </select>
            <label className={p.label} htmlFor="alias-second">
              Second account
            </label>
            <select id="alias-second" className={p.select} value={second} onChange={(e) => setSecond(e.target.value)}>
              <option value="">Not chosen</option>
              {options.map((o) => (
                <option key={o.key} value={o.key}>
                  {o.text}
                </option>
              ))}
            </select>
            <BasisFields id="alias-manual" value={manualBasis} onChange={setManualBasis} />
          </div>
          {(manualProblem || manualBasisProblem) && <p className={p.hint}>{manualProblem || manualBasisProblem}</p>}
          <div className={`${s.actionButtons} ${p.buttons}`}>
            <button
              type="button"
              className={s.secondary}
              disabled={!a || !b || !!manualProblem || !!basisProblem(manualBasis)}
              onClick={() => {
                if (!a || !b) return;
                add(a, b, "examiner", manualBasis);
                setFirst("");
                setSecond("");
                setManualBasis({ basis: "", note: "" });
              }}
            >
              Link as one person
            </button>
          </div>
        </div>
      )}
      </div>
      )}
      <p className={`${p.hint} ${l.status}`} role="status">
        {status}
      </p>
    </section>
  );
}
