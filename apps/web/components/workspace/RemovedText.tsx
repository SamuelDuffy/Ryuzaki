"use client";

import { useEffect, useId, useRef, useState } from "react";
import { errorText, type ApiClient, type ViewRecord } from "@/lib/api/client";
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

function countText(g: RemovedGroup): string {
  if (g.scope === "part") return `cut from ${plural(g.count, "message", "messages")}`;
  if (g.scope === "item") return plural(g.count, "line or item", "lines or items");
  return plural(g.count, "message", "messages");
}

/**
 * Review removed text (F7a): what cleaning left out of the file, per reason, with a few examples.
 * Text is fetched only when the section is opened, held in this component's state only (never
 * stored, logged or saved with the case) and dropped when it is hidden or the file changes.
 */
export function RemovedText({
  open,
  upload,
  client,
  record,
  onClose,
}: {
  open: boolean;
  upload: File | undefined;
  client: ApiClient;
  /** The file of a saved case: opening this section is then recorded in its history. */
  record?: ViewRecord;
  onClose: () => void;
}) {
  // Nothing is rendered while closed, so the detail's spacing is unchanged until it is opened.
  return open ? (
    <div id={REMOVED_TEXT_ID}>
      <Review upload={upload} client={client} record={record} onClose={onClose} />
    </div>
  ) : null;
}

function Review({
  upload,
  client,
  record,
  onClose,
}: {
  upload: File | undefined;
  client: ApiClient;
  record: ViewRecord | undefined;
  onClose: () => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  const [sample, setSample] = useState<RemovedSample | null>(null);
  const [error, setError] = useState("");
  const [shown, setShown] = useState<ReadonlySet<string>>(new Set());
  const id = useId();
  const caseId = record?.caseId;
  const fileId = record?.fileId;

  useEffect(() => {
    heading.current?.focus();
    if (!upload) return;
    let live = true;
    client
      .removedSample(upload, 3, caseId && fileId ? { caseId, fileId } : undefined)
      .then((x) => live && setSample(x))
      .catch((e) => live && setError(errorText(e, "The removed text could not be read. Is the Ryuzaki service running?")));
    return () => {
      live = false;
    };
  }, [upload, client, caseId, fileId]);

  const loading = !!upload && !sample && !error;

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

  const group = (g: RemovedGroup) => {
    const listId = `${id}-${g.reason}`;
    const isShown = shown.has(g.reason);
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
              onClick={() => toggle(g.reason)}
            >
              {isShown ? "Hide examples" : "Show examples"}
            </button>
            <div id={listId}>
              {isShown && (
                <div className={a.sample}>
                  <p className={p.hint}>
                    {g.examples.length === g.count
                      ? g.count === 1
                        ? "The only one."
                        : `All ${g.count.toLocaleString("en-GB")}.`
                      : `The first ${g.examples.length} of ${g.count.toLocaleString("en-GB")}.`}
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
      {upload && (
        <p className={p.hint} role="status">
          {loading
            ? "Reading…"
            : sample
              ? `Loaded: ${plural(sample.groups.length, "kind", "kinds")} of removed text`
              : ""}
        </p>
      )}
      {error && (
        <p className={a.error} role="alert">
          {error}
        </p>
      )}
      <div>
        {sample &&
          (sample.groups.length === 0 ? (
            <p className={p.hint}>Nothing was removed from this file.</p>
          ) : (
            <>
              <p className={`${p.hint} ${r.intro}`}>What Ryuzaki leaves out of this file. Shown here only; not saved.</p>
              <ul className={`${a.list} ${r.reasons}`} aria-label="Removed text by reason">
                {sample.groups.map(group)}
              </ul>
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
