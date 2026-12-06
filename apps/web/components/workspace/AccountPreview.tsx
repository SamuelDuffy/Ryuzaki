"use client";

import { useId, useState } from "react";
import { errorText, type ApiClient, type ViewRecord } from "@/lib/api/client";
import type { AccountSample, SampleMessage } from "@/lib/api/types";
import type { CaseFile } from "@/lib/demo/caseWorkspace";
import s from "./workspace.module.css";
import p from "./AgentPanel.module.css";
import a from "./AccountPreview.module.css";

export const when = (iso: string | null | undefined) =>
  iso
    ? new Date(iso).toLocaleString("en-GB", {
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "UTC",
      }) + " UTC"
    : "No time";

function shownText(x: AccountSample): string {
  const n = x.n_messages;
  if (n === 1) return "The only message";
  if (x.first.length + x.last.length === n) return `All ${n.toLocaleString("en-GB")} messages`;
  return `The first ${x.first.length} and last ${x.last.length} of ${n.toLocaleString("en-GB")} messages`;
}

/**
 * Account preview (F6): the examiner can read a few of one account's messages to check they
 * picked the right person. Text is fetched only on request, held in this component's state
 * only (never stored, logged or saved with the case) and dropped on Hide.
 */
export function AccountPreview({
  file,
  upload,
  client,
  record,
}: {
  file: CaseFile;
  upload: File | undefined;
  client: ApiClient;
  /** The file of a saved case: showing messages is then recorded in its history. */
  record?: ViewRecord;
}) {
  const names = [...file.accounts, ...(file.smallAccounts ?? [])].map((x) => x.name);
  const [account, setAccount] = useState(names[0] ?? "");
  const [sample, setSample] = useState<AccountSample | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const id = useId();
  const listId = `${id}-messages`;

  if (!names.length) return null;

  const hide = () => {
    setSample(null);
    setError("");
  };

  const show = async () => {
    if (!upload || loading) return;
    setLoading(true);
    setError("");
    try {
      setSample(await client.accountSample(upload, account, 5, record));
    } catch (e) {
      setError(errorText(e, "The messages could not be read. Is the Ryuzaki service running?"));
    } finally {
      setLoading(false);
    }
  };

  const item = (m: SampleMessage) => (
    <li key={m.position} className={a.message}>
      <span className={a.meta}>
        Message <span className={s.num}>{m.position.toLocaleString("en-GB")}</span>, {when(m.timestamp_utc)}
      </span>
      <span className={a.text}>
        {m.text}
        {m.truncated && <span className={s.factNote}> (cut short)</span>}
      </span>
    </li>
  );

  return (
    <details className={`${a.box} ${s.more}`}>
      <summary className={s.h3}>Check an account</summary>
      <p className={s.legend}>
        Reading messages can sway your view of the writing. Look only to confirm you have the right
        person.
      </p>
      {upload && !record && <p className={p.hint}>Not recorded: this file isn’t in a saved case.</p>}
      <div className={p.row}>
        <span className={a.field}>
          <label className={p.label} htmlFor={`${id}-account`}>
            Account
          </label>
          <select
            id={`${id}-account`}
            className={p.select}
            value={account}
            onChange={(e) => {
              setAccount(e.target.value);
              hide();
            }}
          >
            {names.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </span>
        <button
          type="button"
          className={`${s.secondary} ${a.toggle}`}
          aria-expanded={!!sample}
          aria-controls={listId}
          disabled={!upload}
          aria-busy={loading}
          onClick={sample ? hide : show}
        >
          {loading ? "Reading…" : sample ? "Hide messages" : "Show messages"}
        </button>
      </div>
      {!upload && <p className={p.hint}>Demo files have no messages to show.</p>}
      {error && (
        <p className={a.error} role="alert">
          {error}
        </p>
      )}
      <div id={listId} aria-live="polite">
        {sample && (
          <div className={a.sample}>
            <p className={p.hint}>
              {sample.n_messages === 0
                ? `${account} has no usable messages in this file.`
                : `${shownText(sample)} from ${account}, as Ryuzaki reads them. Shown here only; not saved.`}
            </p>
            <ol className={a.list} aria-label={`First messages from ${account}`}>
              {sample.first.map(item)}
            </ol>
            {sample.last.length > 0 && (
              <>
                {sample.last[0].position > sample.first.length + 1 && (
                  <p className={a.gap}>
                    <span className={s.num}>
                      {(sample.last[0].position - sample.first.length - 1).toLocaleString("en-GB")}
                    </span>{" "}
                    messages not shown
                  </p>
                )}
                <ol className={a.list} aria-label={`Last messages from ${account}`}>
                  {sample.last.map(item)}
                </ol>
              </>
            )}
          </div>
        )}
      </div>
    </details>
  );
}
