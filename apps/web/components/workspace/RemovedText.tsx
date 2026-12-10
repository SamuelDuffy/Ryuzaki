"use client";

import { useEffect, useId, useRef, useState } from "react";
import { api, errorText, type ViewRecord } from "@/lib/api/client";
import type { RemovedExample, RemovedGroup, RemovedSample } from "@/lib/api/types";
import { when } from "./AccountPreview";
import s from "./workspace.module.css";
import p from "./AgentPanel.module.css";
import a from "./AccountPreview.module.css";
import r from "./RemovedText.module.css";

/** The id the "Review removed text" toggle points its `aria-controls` at while open. */
export const REMOVED_TEXT_ID = "removed-text";

const plural = (n: number, one: string, many: string) =>
  `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;

/** A chosen account in this file: the removed text defaults to these accounts. */
export type ChosenAccount = { account: string; role: "questioned" | "known" };

const ROLE_TEXT = { questioned: "questioned writing", known: "known writing" } as const;
const who = (c: ChosenAccount) => `${c.account} (${ROLE_TEXT[c.role]})`;

/** One fetched result: the whole file (account null) or one chosen account. */
type Part = { account: ChosenAccount | null; sample: RemovedSample };

function scopeText(scoped: boolean, nAccounts: number): string {
  if (!scoped) return "this file";
  return nAccounts === 1 ? "this account" : "these accounts";
}

/** How many of a reason's removed messages are shown. */
function shownOf(n: number, count: number): string {
  if (n !== count) return `${n} of ${count.toLocaleString("en-GB")}, spread across the file.`;
  return count === 1 ? "The only one." : `All ${count.toLocaleString("en-GB")}.`;
}

function countText(g: RemovedGroup): string {
  if (g.scope === "part") return `cut from ${plural(g.count, "message", "messages")}`;
  if (g.scope === "item") return plural(g.count, "line or item", "lines or items");
  return plural(g.count, "message", "messages");
}

/**
 * Review removed text (F7a): what cleaning left out of the file, per reason, with a few examples
 * spread across the file. When the file holds the chosen questioned and/or known account, only
 * those accounts are asked for (one request each, so the record names each account); "Whole
 * file" widens it. Text is fetched only when the section is opened, held in this component's
 * state only (never stored, logged or saved with the case) and dropped when it is hidden, the
 * scope changes or the file changes.
 */
export function RemovedText({
  open,
  upload,
  record,
  accounts,
  onClose,
}: {
  open: boolean;
  upload: File | undefined;
  /** The file of a saved case: opening this section is then recorded in its history. */
  record?: ViewRecord;
  /** The chosen questioned/known accounts that are in this file (questioned first). */
  accounts: ChosenAccount[];
  onClose: () => void;
}) {
  // Nothing is rendered while closed, so the detail's spacing is unchanged until it is opened.
  return open ? (
    <div id={REMOVED_TEXT_ID}>
      <Review upload={upload} record={record} accounts={accounts} onClose={onClose} />
    </div>
  ) : null;
}

function Review({
  upload,
  record,
  accounts,
  onClose,
}: {
  upload: File | undefined;
  record: ViewRecord | undefined;
  accounts: ChosenAccount[];
  onClose: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [wholeFile, setWholeFile] = useState(false);
  const [parts, setParts] = useState<Part[] | null>(null);
  const [error, setError] = useState("");
  const [shown, setShown] = useState<ReadonlySet<string>>(new Set());
  const id = useId();
  const caseId = record?.caseId;
  const fileId = record?.fileId;
  const scoped = !wholeFile && accounts.length > 0;
  // A stable key for the effect: the accounts asked for, or the whole file.
  const scopeKey = scoped ? JSON.stringify(accounts.map((c) => [c.account, c.role])) : "";

  useEffect(() => {
    heading.current?.focus();
  }, []);

  useEffect(() => {
    if (!upload) return;
    let live = true;
    setParts(null);
    setError("");
    setShown(new Set());
    const rec = caseId && fileId ? { caseId, fileId } : undefined;
    const asked: (ChosenAccount | null)[] = scopeKey
      ? (JSON.parse(scopeKey) as [string, ChosenAccount["role"]][]).map(([account, role]) => ({ account, role }))
      : [null];
    Promise.all(
      asked.map((c) =>
        api
          .removedSample(upload, { n: 3, spread: true, ...(c ? { speaker: c.account } : {}) }, rec)
          .then((sample): Part => ({ account: c, sample })),
      ),
    )
      .then((x) => live && setParts(x))
      .catch((e) => live && setError(errorText(e, "The removed text could not be read. Is the Ryuzaki service running?")));
    return () => {
      live = false;
    };
  }, [upload, caseId, fileId, scopeKey]);

  const loading = !!upload && !parts && !error;
  const nKinds = parts ? parts.reduce((n, x) => n + x.sample.groups.length, 0) : 0;

  const toggle = (reason: string) =>
    setShown((old) => {
      const next = new Set(old);
      if (!next.delete(reason)) next.add(reason);
      return next;
    });

  const example = (e: RemovedExample) => (
    <li key={e.position} className={a.message}>
      <span className={a.meta}>
        {e.speaker}, {when(e.timestamp_utc)}
      </span>
      <span className={a.text}>
        {e.text}
        {e.truncated && <span className={s.factNote}> (cut short)</span>}
      </span>
    </li>
  );

  const group = (g: RemovedGroup, k: number) => {
    const key = `${k}-${g.reason}`;
    const listId = `${id}-${key}`;
    const isShown = shown.has(key);
    return (
      <li key={g.reason} className={a.message}>
        <span>
          {g.label}: <span className={s.factNote}>{countText(g)}</span>
        </span>
        {g.has_examples && g.examples.length > 0 && (
          <>
            <button
              type="button"
              className={s.inlineAction}
              aria-expanded={isShown}
              aria-controls={listId}
              aria-label={`${isShown ? "Hide" : "Show"} examples: ${g.label}`}
              onClick={() => toggle(key)}
            >
              {isShown ? "Hide examples" : "Show examples"}
            </button>
            <div id={listId}>
              {isShown && (
                <div className={a.sample}>
                  <p className={p.hint}>
                    {shownOf(g.examples.length, g.count)}
                  </p>
                  <ol className={a.list} aria-label={`Examples: ${g.label}`}>
                    {g.examples.map(example)}
                  </ol>
                </div>
              )}
            </div>
          </>
        )}
      </li>
    );
  };

  return (
    <div className={a.box}>
      <h3 ref={heading} tabIndex={-1} className={s.h3}>
        Removed text
      </h3>
      <p className={s.legend}>
        Reading removed text can sway your view of the writing. Look only to check that the cleaning
        was right.
      </p>
      {upload && !record && <p className={p.hint}>Not recorded: this file isn’t in a saved case.</p>}
      {!upload && <p className={p.hint}>Demo files have no removed text to show.</p>}
      {upload && accounts.length > 0 && (
        <p className={p.hint}>
          {scoped ? `Showing: ${accounts.map(who).join(" and ")}. ` : "Showing: the whole file. "}
          <button type="button" className={s.inlineAction} onClick={() => setWholeFile(scoped)}>
            {scoped ? "Whole file" : `Chosen account${accounts.length === 1 ? "" : "s"} only`}
          </button>
        </p>
      )}
      {upload && (
        <p className={p.hint} role="status">
          {loading && "Reading…"}
          {!loading && parts && `Loaded: ${plural(nKinds, "kind", "kinds")} of removed text`}
        </p>
      )}
      {error && (
        <p className={a.error} role="alert">
          {error}
        </p>
      )}
      <div>
        {parts &&
          (nKinds === 0 ? (
            <p className={p.hint}>
              {scoped ? `Nothing was removed from ${accounts.length === 1 ? "this account" : "these accounts"}.` : "Nothing was removed from this file."}
            </p>
          ) : (
            <>
              <p className={`${p.hint} ${r.intro}`}>
                What Ryuzaki leaves out of {scopeText(scoped, accounts.length)}. Shown here only; not saved.
              </p>
              {parts.map((x, k) => (
                <div key={x.account?.account ?? ""}>
                  {parts.length > 1 && x.account && <p className={p.label}>{who(x.account)}</p>}
                  {x.sample.groups.length === 0 ? (
                    <p className={p.hint}>Nothing was removed.</p>
                  ) : (
                    <ul
                      className={`${a.list} ${r.reasons}`}
                      aria-label={x.account ? `Removed text by reason: ${x.account.account}` : "Removed text by reason"}
                    >
                      {x.sample.groups.map((g) => group(g, k))}
                    </ul>
                  )}
                </div>
              ))}
            </>
          ))}
      </div>
      <div className={r.footer}>
        <button type="button" className={s.inlineAction} onClick={onClose}>
          Hide removed text
        </button>
      </div>
    </div>
  );
}
