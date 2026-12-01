"use client";

import { useRef, useState, type RefObject } from "react";
import {
  linked,
  linkGroups,
  pairKey,
  refKey,
  sameRef,
  suggestAliases,
  type AccountRef,
  type AliasLink,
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

/**
 * Linked accounts (F6) and name-based suggestions (A6). The examiner links two accounts they
 * believe are one person; a suggestion is only applied when they press Link. Links are a
 * recorded note on the case: a comparison still uses exactly one account per side.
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

  const focusLater = (el: RefObject<HTMLHeadingElement | null>) =>
    requestAnimationFrame(() => (el.current ?? panelHeading.current)?.focus());

  const add = (x: AccountRef, y: AccountRef, source: AliasLink["source"]) => {
    setLinks([...shown, { a: x, b: y, source }]);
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
    return `${role} uses only ${r.account}’s messages. Its linked accounts are not added.`;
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
        kept with the case as your record. A comparison still uses one account on each side, so
        linked accounts are never combined. Suggestions use account names only, never messages.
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
            linked until you press Link.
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
            {suggestions.map((g) => (
              <li key={pairKey(g.a, g.b)} className={`${p.result} ${p.proposal}`}>
                <p className={p.sides}>
                  <Account r={g.a} files={files} filled={false} />
                  <Account r={g.b} files={files} filled={false} />
                </p>
                <div className={l.foot}>
                  <span className={p.hint}>{g.reason}</span>
                  <span className={s.actionButtons}>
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
                      className={s.secondary}
                      aria-label={`Link ${label(g.a)} and ${label(g.b)} as one person`}
                      onClick={() => add(g.a, g.b, "suggestion")}
                    >
                      Link
                    </button>
                  </span>
                </div>
              </li>
            ))}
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
          </div>
          {manualProblem && <p className={p.hint}>{manualProblem}</p>}
          <div className={`${s.actionButtons} ${p.buttons}`}>
            <button
              type="button"
              className={s.secondary}
              disabled={!a || !b || !!manualProblem}
              onClick={() => {
                if (!a || !b) return;
                add(a, b, "examiner");
                setFirst("");
                setSecond("");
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
