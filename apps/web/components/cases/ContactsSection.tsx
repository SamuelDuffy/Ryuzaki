"use client";

// RP06: case-local contacts and explicit calls, a section of the Communications tab. One record
// per exhibit-scoped account key (the same refs the Evidence and Communications views use): the
// same name in another exhibit is another record, reported and never merged; a name with
// several native user ids, or a display name several addresses use, is marked ambiguous.
import { contextApi, type CallRecord, type ContactRecord } from "@/lib/api/context";
import { fmtDateTime } from "@/lib/caseScope";
import v from "./caseView.module.css";
import c from "./context.module.css";
import m from "./modules.module.css";
import { LoadNote, ModuleHead, PartialNote } from "./ModuleParts";
import { shown, useLoad, useWorkspace } from "./workspace";

const AMBIGUITY: Record<string, string> = {
  name_has_several_native_ids: "this name has several native user ids in the source",
  display_name_shared: "another account in this exhibit uses the same display name",
};
const CALL: Record<string, string> = {
  telegram_phone_call: "Telegram call",
  discord_call: "Discord call",
};

function roles(x: ContactRecord): string {
  const parts = [
    x.n_sent ? `sent ${x.n_sent}` : null,
    x.n_to ? `To ${x.n_to}` : null,
    x.n_cc ? `Cc ${x.n_cc}` : null,
    x.n_bcc ? `Bcc ${x.n_bcc}` : null,
    x.n_calls ? `calls ${x.n_calls}` : null,
  ];
  return parts.filter(Boolean).join(" · ") || "–";
}

function useSource() {
  const { go, loc } = useWorkspace();
  /** Narrow to the record's exhibit (and to the account when it sent messages there). */
  return (fileId: string, accountRef?: string) =>
    go(
      {
        tab: "evidence",
        scope: {
          fileIds: [fileId],
          accountRefs: accountRef ? [accountRef] : [],
          kinds: loc.scope.kinds,
        },
      },
      true,
    );
}

function ContactRow({ x, nameOnly, onSource }: { x: ContactRecord; nameOnly: boolean; onSource: () => void }) {
  return (
    <tr data-testid="contact" data-file={x.file_id} data-ambiguous={x.ambiguity.length ? "true" : undefined}>
      <td>
        <span className={c.who}>{x.label}</span>
        {x.display_names.length > 0 && <span className={c.sub}>Display name: {x.display_names.join(", ")}</span>}
        {x.native_ids.length > 0 && <span className={c.sub}>Native user id: {x.native_ids.join(", ")}</span>}
        {nameOnly && (
          <span className={c.sub} data-state="display-name-only">
            Display name only: same-name accounts cannot be told apart
          </span>
        )}
      </td>
      <td>
        <span className={v.ex}>{x.file_id}</span>
      </td>
      <td>{roles(x)}</td>
      <td>
        {x.ambiguity.map((a) => (
          <span key={a} className={c.flag} data-state="ambiguous-contact">
            Ambiguous: {AMBIGUITY[a] ?? a}
          </span>
        ))}
        {x.same_label_elsewhere.length > 0 && (
          <span className={c.sub} data-state="same-name-elsewhere">
            Same name in {x.same_label_elsewhere.join(", ")} · separate record, not merged
          </span>
        )}
        {!x.ambiguity.length && !x.same_label_elsewhere.length && <span className={c.sub}>–</span>}
      </td>
      <td>
        <button type="button" className={c.link} onClick={onSource}>
          Show in source
        </button>
      </td>
    </tr>
  );
}

function CallRow({ x, tz, onSource }: { x: CallRecord; tz: string; onSource: () => void }) {
  const t = x.timestamp;
  return (
    <tr data-testid="call" data-file={x.file_id}>
      <td>
        <span className={c.who}>{x.caller_label ?? "caller not stated"}</span>
        <span className={c.sub}>
          {CALL[x.basis] ?? x.basis} · source item {x.source_item}
          {x.native_id && ` · id ${x.native_id}`}
        </span>
      </td>
      <td>
        <span className={v.ex}>{x.file_id}</span>
      </td>
      <td>
        {t.utc ? fmtDateTime(t.utc, tz) : "no time"}
        <span className={c.sub}>
          {x.native_time ? `as written: ${x.native_time}` : "no time in the source"}
          {t.status === "assumed" && " · no zone, read as UTC"}
        </span>
      </td>
      <td>
        {x.duration_s != null ? `${x.duration_s} s` : "not stated"}
        {x.outcome && <span className={c.sub}>outcome: {x.outcome}</span>}
        {x.ended_native_time && <span className={c.sub}>ended: {x.ended_native_time}</span>}
      </td>
      <td>
        <button type="button" className={c.link} onClick={onSource}>
          Show exhibit
        </button>
      </td>
    </tr>
  );
}

export function ContactsSection() {
  const { caseData, loc, pin, accounts } = useWorkspace();
  const nameOnly = new Set((accounts?.list ?? []).filter((a) => a.nameOnly).map((a) => a.ref));
  const fileIds = loc.scope.fileIds;
  const key = caseData.files.length ? `contacts|${caseData.case_id}|${fileIds.join()}` : null;
  const [state, retry] = useLoad(
    key,
    () =>
      contextApi.contacts(caseData.case_id, {
        fileIds,
        snapshotId: pin.current ?? undefined,
      }),
    "The contacts could not be read.",
  );
  const source = useSource();
  const data = shown(state);
  const p = data?.result.payload;
  if (!key) return null;
  return (
    <section className={m.card} aria-labelledby="contacts-h" data-testid="contacts">
      <ModuleHead
        id="contacts-h"
        title="Contacts"
        meta={p ? `${p.contacts.length} records · ${p.calls.length} calls · all records of the scoped exhibits` : undefined}
      />
      <LoadNote state={state} what="contact list" onRetry={retry} />
      {data && p && (
        <>
          <PartialNote sources={data.sources} />
          <table className={c.wide} aria-label="Contacts">
            <thead>
              <tr>
                <th scope="col">Contact</th>
                <th scope="col">Exhibit</th>
                <th scope="col">Observed</th>
                <th scope="col">Notes</th>
                <th scope="col">
                  <span className={m.srOnly}>Source</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {p.contacts.map((x) => (
                <ContactRow key={x.contact_id} x={x} nameOnly={nameOnly.has(x.account.account_ref)} onSource={() => source(x.file_id, x.n_sent ? x.account.account_ref : undefined)} />
              ))}
            </tbody>
          </table>
          {p.calls.length > 0 && (
            <table className={c.wide} aria-label="Calls">
              <thead>
                <tr>
                  <th scope="col">Call</th>
                  <th scope="col">Exhibit</th>
                  <th scope="col">Time</th>
                  <th scope="col">Duration</th>
                  <th scope="col">
                    <span className={m.srOnly}>Source</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {p.calls.map((x) => (
                  <CallRow key={x.call_id} x={x} tz={loc.scope.tz} onSource={() => source(x.file_id)} />
                ))}
              </tbody>
            </table>
          )}
          <p className={m.foot}>
            One record per exhibit-scoped account. Equal names in different exhibits are listed as separate records and never merged. Calls are listed only
            where the export records them
            {p.support.some((s) => s.calls === "unsupported_by_reader") &&
              ` (not read for ${p.support
                .filter((s) => s.calls === "unsupported_by_reader")
                .map((s) => s.file_id)
                .join(", ")})`}
            .
          </p>
        </>
      )}
    </section>
  );
}
