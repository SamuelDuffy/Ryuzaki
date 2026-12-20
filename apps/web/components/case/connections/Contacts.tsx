"use client";

// RP06: case-local contacts and explicit calls, under Communications. One record per
// exhibit-scoped account key (the same refs the Evidence and Communications views use): the same
// name in another exhibit is another record, reported and never merged; a name with several
// native user ids, or a display name several addresses use, is marked ambiguous. A row's source
// opens in Evidence, narrowed to its exhibit (and account when it sent messages there).
import { contextApi, type CallRecord, type ContactRecord } from "@/lib/api/context";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { Button, DataTable, HelpTip, Panel, Timestamp, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { LoadState, PartialNote } from "../timeline/states";
import s from "../timeline/timeline.module.css";

const AMBIGUITY: Record<string, string> = {
  name_has_several_native_ids: "this name has several native user ids in the source",
  display_name_shared: "another account in this exhibit uses the same display name",
};
const CALL: Record<string, string> = { telegram_phone_call: "Telegram call", discord_call: "Discord call" };

function roles(x: ContactRecord): string {
  const parts = [
    x.n_sent ? `sent ${x.n_sent}` : null,
    x.n_to ? `To ${x.n_to}` : null,
    x.n_cc ? `Cc ${x.n_cc}` : null,
    x.n_bcc ? `Bcc ${x.n_bcc}` : null,
    x.n_calls ? `calls ${x.n_calls}` : null,
  ];
  return parts.filter(Boolean).join(" · ") || "none";
}

export function Contacts() {
  const { caseData, loc, pin, accounts, go } = useWorkspace();
  const nameOnly = new Set((accounts?.list ?? []).filter((a) => a.nameOnly).map((a) => a.ref));
  const fileIds = loc.scope.fileIds;
  const key = caseData.files.length ? `contacts|${caseData.case_id}|${fileIds.join()}` : null;
  const [state, retry] = useLoad(key, () => contextApi.contacts(caseData.case_id, { fileIds, snapshotId: pin.current ?? undefined }), "The contacts could not be read.");
  const data = shown(state);
  const p = data?.result.payload;
  const source = (fileId: string, accountRef?: string) =>
    go({ tab: "evidence", scope: { fileIds: [fileId], accountRefs: accountRef ? [accountRef] : [], kinds: loc.scope.kinds } }, true);
  if (!key) return null;

  const contactCols: Column<ContactRecord>[] = [
    {
      id: "who",
      header: "Contact",
      cell: (x) => (
        <>
          <span className={s.who}>{x.label}</span>
          {x.display_names.length > 0 && <span className={s.sub}>Display name: {x.display_names.join(", ")}</span>}
          {x.native_ids.length > 0 && <span className={s.sub}>Native user id: {x.native_ids.join(", ")}</span>}
          {nameOnly.has(x.account.account_ref) && (
            <span className={s.sub} data-state="display-name-only">
              Display name only: same-name accounts cannot be told apart
            </span>
          )}
        </>
      ),
      sortValue: (x) => x.label,
    },
    { id: "ex", header: "Exhibit", cell: (x) => <span className={s.mono}>{x.file_id}</span>, sortValue: (x) => x.file_id, width: "80px" },
    { id: "obs", header: "Observed", cell: (x) => roles(x) },
    {
      id: "notes",
      header: "Notes",
      cell: (x) => (
        <>
          {x.ambiguity.map((a) => (
            <span key={a} className={s.sub} data-state="ambiguous-contact">
              Ambiguous: {AMBIGUITY[a] ?? a}
            </span>
          ))}
          {x.same_label_elsewhere.length > 0 && (
            <span className={s.sub} data-state="same-name-elsewhere">
              Same name in {x.same_label_elsewhere.join(", ")} · separate record, not merged
            </span>
          )}
        </>
      ),
    },
    {
      id: "src",
      header: <span className={u.srOnly}>Source</span>,
      headerText: "Source",
      width: "130px",
      align: "end",
      cell: (x) => (
        <Button small variant="ghost" onClick={() => source(x.file_id, x.n_sent ? x.account.account_ref : undefined)}>
          Show in source
        </Button>
      ),
    },
  ];
  const callCols: Column<CallRecord>[] = [
    {
      id: "who",
      header: "Call",
      cell: (x) => (
        <>
          <span className={s.who}>{x.caller_label ?? "caller not stated"}</span>
          <span className={s.sub}>
            {CALL[x.basis] ?? x.basis} · source item {x.source_item}
            {x.native_id && ` · id ${x.native_id}`}
          </span>
        </>
      ),
    },
    { id: "ex", header: "Exhibit", cell: (x) => <span className={s.mono}>{x.file_id}</span>, width: "80px" },
    {
      id: "t",
      header: "Time",
      cell: (x) => (
        <>
          <Timestamp value={x.timestamp.utc} zone={loc.scope.tz} assumed={x.timestamp.status === "assumed"} />
          <span className={s.sub}>{x.native_time ? `as written: ${x.native_time}` : "no time in the source"}</span>
        </>
      ),
      sortValue: (x) => x.timestamp.utc ?? null,
    },
    {
      id: "d",
      header: "Duration",
      cell: (x) => (
        <>
          {x.duration_s != null ? `${x.duration_s} s` : "not stated"}
          {x.outcome && <span className={s.sub}>outcome: {x.outcome}</span>}
          {x.ended_native_time && <span className={s.sub}>ended: {x.ended_native_time}</span>}
        </>
      ),
    },
    {
      id: "src",
      header: <span className={u.srOnly}>Source</span>,
      headerText: "Source",
      width: "130px",
      align: "end",
      cell: (x) => (
        <Button small variant="ghost" onClick={() => source(x.file_id)}>
          Show exhibit
        </Button>
      ),
    },
  ];
  const unread = p?.support.filter((x) => x.calls === "unsupported_by_reader").map((x) => x.file_id) ?? [];

  return (
    <Panel
      title="Contacts and calls"
      titleId="contacts-h"
      data-testid="contacts"
      flush
      meta={p ? `${p.contacts.length} records · ${p.calls.length} calls · all records of the scoped exhibits` : undefined}
      help={
        <HelpTip title="Contacts and calls">
          One record per exhibit-scoped account. Equal names in different exhibits are separate records and never merged. Calls are listed only where the export
          records them.
        </HelpTip>
      }
    >
      <LoadState state={state} what="contact list" onRetry={retry} />
      {data && p && (
        <>
          <PartialNote sources={data.sources} />
          <DataTable
            caption="Contacts"
            hideCaption
            columns={contactCols}
            rows={p.contacts}
            rowKey={(x) => x.contact_id}
            onOpen={(x) => source(x.file_id, x.n_sent ? x.account.account_ref : undefined)}
            rowLabel={(x) => `${x.label} (${x.file_id})`}
            rowAttrs={(x) => ({ "data-testid": "contact", "data-file": x.file_id, "data-ambiguous": x.ambiguity.length ? "true" : undefined })}
          />
          {p.calls.length > 0 && (
            <DataTable
              caption="Calls"
              hideCaption
              columns={callCols}
              rows={p.calls}
              rowKey={(x) => x.call_id}
              onOpen={(x) => source(x.file_id)}
              rowAttrs={(x) => ({ "data-testid": "call", "data-file": x.file_id })}
            />
          )}
          {unread.length > 0 && <p className={s.foot}>Calls are not read for {unread.join(", ")}.</p>}
        </>
      )}
    </Panel>
  );
}
