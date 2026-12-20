"use client";

// Connections > Communications. The selected (focus) account and its typed relationship list:
// observed edges only (direct messages, listed email recipients, replies and, when asked for,
// group co-posting), as a keyboard table, with the capped one-hop diagram as a second view of the
// same edges. A relationship row opens in the inspector with its type, direction, basis and
// supporting records (each opens in Evidence, the audited view). Examiner assertions (account
// links you or a suggestion made) are listed apart and never drawn as observed edges. Edge types
// an exhibit cannot produce are reported as unavailable with the reason, never guessed. Contacts
// and calls follow. No association, relationship or identity conclusion is drawn.
import { useCallback, useEffect, useMemo, useState } from "react";
import { ApiError, api, errorText } from "@/lib/api/client";
import type { CaseCommunicationsResponse, CommunicationEdge, CommunicationEdgeRecordsPage, CommunicationEdgesPage } from "@/lib/api/types";
import { scopeBounds } from "@/lib/caseScope";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import {
  AvailabilityState,
  Button,
  ButtonLink,
  DataTable,
  EvidenceRef,
  Facts,
  FilterBar,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { PagedFoot, usePagedRecords, type RecordPage } from "../timeline/RecordList";
import { fromEvent, type TimelineRecord } from "../timeline/records";
import { LoadState, PartialNote, PolicyLabel } from "../timeline/states";
import s from "../timeline/timeline.module.css";
import { Contacts } from "./Contacts";
import { DIR, EgoView, TYPE, TypeSwatch } from "./EgoView";

const EDGE_TYPES = ["direct", "recipient", "reply", "co_post"] as const;
const DEFAULT_TYPES = "direct,recipient,reply";
const REASON: Record<string, string> = {
  importer_has_no_reply_ids: "the export format has no reply ids",
  importer_has_no_recipient_field: "the export format doesn’t record recipients",
  recipients_not_stated: "no message in these exhibits lists a readable recipient",
  importer_has_no_conversation_kind: "the export format doesn’t say whether a conversation is direct or a group",
  conversation_kind_unknown: "the export doesn’t say whether this conversation is direct or a group",
  not_a_direct_conversation: "no direct conversation in these exhibits",
  not_a_group_conversation: "no group conversation in these exhibits",
  source_unavailable: "the exhibit can’t be read",
};
const ROLE: Record<string, string> = {
  sent: "sent",
  received: "received",
  reply_child: "the reply",
  reply_parent: "replied to",
  focus_post: "focus post",
  neighbor_post: "account’s post",
};
const UNIT: Record<string, [string, string]> = {
  message: ["message", "messages"],
  reply_event: ["reply", "replies"],
  shared_conversation: ["shared conversation", "shared conversations"],
};
const PLATFORM: Record<string, string> = { discord: "Discord", telegram: "Telegram", whatsapp: "WhatsApp", email: "Email", mapped: "Mapped records" };
const BASIS: Record<string, string> = {
  account_names: "account names",
  case_documents: "case documents",
  examiner_knowledge: "examiner knowledge",
  other: "other",
};
const unit = (x: CommunicationEdge) => (UNIT[x.count_unit] ?? [x.count_unit, x.count_unit])[x.count === 1 ? 0 : 1];
const edgeName = (x: CommunicationEdge) => `${TYPE[x.edge_type]} ${DIR[x.direction]} with ${x.neighbor.label}`;

/** The focus account: one of the scope's accounts (exhibit-scoped), grouped by exhibit. */
function FocusSelect({ focus, onFocus }: { focus: string | null; onFocus: (ref: string) => void }) {
  const { caseData, loc, accounts } = useWorkspace();
  const files = loc.scope.fileIds.length ? caseData.files.filter((f) => loc.scope.fileIds.includes(f.file_id)) : caseData.files;
  return (
    <label className={s.inline}>
      <span>Focus account</span>
      <select className={u.input} aria-label="Focus account" value={focus ?? ""} onChange={(x) => x.target.value && onFocus(x.target.value)}>
        <option value="">choose</option>
        {files.map((f) => (
          <optgroup key={f.file_id} label={`${f.file_id} ${f.filename}`}>
            {(accounts?.list ?? [])
              .filter((a) => a.fileId === f.file_id)
              .map((a) => (
                <option key={a.ref} value={a.ref}>
                  {a.label} ({a.fileId}, {PLATFORM[f.preview.format] ?? f.preview.format}, {a.n})
                </option>
              ))}
          </optgroup>
        ))}
      </select>
    </label>
  );
}

type EdgeRecord = TimelineRecord & { role: string };

/** The inspector body for one relationship: what it is, on what basis, and its records. */
function EdgeEvidence({ edge, focus, snapshot, onFocus }: { edge: CommunicationEdge; focus: string; snapshot: string; onFocus: (ref: string) => void }) {
  const w = useWorkspace();
  const { base } = useCaseShell();
  const { caseData, loc, go } = w;
  const tz = loc.scope.tz;
  const [info, setInfo] = useState<CommunicationEdgeRecordsPage | null>(null);
  const load = useCallback(
    async (cursor: string | null): Promise<RecordPage> => {
      const r = await api.communicationEdgeRecords(caseData.case_id, edge.edge_id, {
        focus,
        fileIds: loc.scope.fileIds,
        ...scopeBounds(loc.scope),
        includeAssumed: loc.scope.assumed,
        snapshotId: w.pin.current ?? snapshot,
        limit: 50,
        cursor: cursor ?? undefined,
      });
      if (!cursor) setInfo(r);
      return {
        rows: r.records.map((x) => {
          const rec = fromEvent(x.event);
          const listed = x.header_fields.length ? `listed in ${x.header_fields.join(", ")}` : null;
          const note = x.outside_scope ? "outside the scope" : listed;
          return { ...rec, role: ROLE[x.role] ?? x.role, notes: note ? [note, ...rec.notes] : rec.notes } as EdgeRecord;
        }),
        total: r.n_records,
        next: r.next_cursor ?? null,
      };
    },
    [caseData.case_id, edge.edge_id, focus, loc.scope, snapshot, w.pin],
  );
  const pages = usePagedRecords(JSON.stringify([edge.edge_id, focus, loc.scope, w.epoch]), load);
  const x = info?.edge ?? edge;
  const open = (r: TimelineRecord) => go({ tab: "evidence", merge: { ...r.params } }, true);
  const cols: Column<EdgeRecord>[] = [
    { id: "t", header: "Time", cell: (r) => <Timestamp value={r.utc} zone={tz} style="short" assumed={r.status === "assumed"} /> },
    { id: "r", header: "Record", cell: (r) => <span className={s.mono}>{r.label}</span>, nowrap: true, width: "84px" },
    {
      id: "role",
      header: "Role",
      cell: (r) => (
        <>
          {r.role}
          {r.notes.length > 0 && <span className={s.sub}>{r.notes.join(" · ")}</span>}
        </>
      ),
    },
    {
      id: "o",
      header: <span className={u.srOnly}>Open</span>,
      headerText: "Open",
      width: "52px",
      align: "end",
      cell: (r) => (
        <Button
          small
          variant="ghost"
          icon="external"
          label={`Open ${r.label} in Evidence`}
          onClick={(e) => {
            e.stopPropagation();
            open(r);
          }}
        />
      ),
    },
  ];
  return (
    <div data-testid="edge-drawer">
      <InspectorSection title="Observed relationship">
        <Facts
          items={[
            [
              "Type",
              <span key="t" className={s.typeCell}>
                <TypeSwatch t={x.edge_type} /> {TYPE[x.edge_type]}
              </span>,
            ],
            ["Direction", DIR[x.direction]],
            [
              "Account",
              <span key="a">
                {x.neighbor.label} <span className={s.mono}>{x.neighbor.file_id}</span>
              </span>,
            ],
            [
              "Count",
              <span key="c">
                {x.count} {unit(x)} · {x.n_records} record{x.n_records === 1 ? "" : "s"}
                {x.n_focus_posts != null && (
                  <span className={s.sub}>
                    focus posted {x.n_focus_posts}, account posted {x.n_neighbor_posts}
                  </span>
                )}
              </span>,
            ],
            ...(x.header_fields.length ? ([["Header field", x.header_fields.join(", ")]] as [string, string][]) : []),
            [
              "Observed",
              x.first_utc ? (
                <span key="o">
                  <Timestamp value={x.first_utc} zone={tz} /> – <Timestamp value={x.last_utc ?? x.first_utc} zone={tz} />
                </span>
              ) : (
                "no dated record"
              ),
            ],
            [
              "Basis",
              "Observed in the exhibits: messages, listed recipients or reply ids as the export records them. Not an association or identity finding.",
            ],
            ...(x.n_time_assumed > 0 || x.n_time_unknown > 0 || x.n_parents_outside_scope > 0
              ? ([
                  [
                    "Caveats",
                    [
                      x.n_time_assumed ? `${x.n_time_assumed} with assumed time` : "",
                      x.n_time_unknown ? `${x.n_time_unknown} with no time` : "",
                      x.n_parents_outside_scope ? `${x.n_parents_outside_scope} replied-to record outside the scope` : "",
                    ]
                      .filter(Boolean)
                      .join(" · "),
                  ],
                ] as [string, string][])
              : []),
          ]}
        />
        <div className={s.actions}>
          <Button small icon="users" onClick={() => onFocus(x.neighbor.account.account_ref)}>
            Make focus
          </Button>
          <ButtonLink small variant="ghost" icon="timeline" href={`${base}#timeline?a=${x.neighbor.account.account_ref}`}>
            Account in Timeline
          </ButtonLink>
        </div>
      </InspectorSection>
      {info?.conversations && info.conversations.length > 0 && (
        <InspectorSection title={`Shared conversations (${info.n_conversations})`}>
          <ul className={s.list}>
            {info.conversations.map((c) => (
              <li key={c.conversation.conversation_ref}>
                <span className={s.mono}>{c.conversation.conversation_ref.slice(0, 8)}</span>
                <span>
                  focus {c.n_focus_posts}, account {c.n_neighbor_posts}
                </span>
                {c.first_utc && (
                  <span className={s.muted}>
                    <Timestamp value={c.first_utc} zone={tz} style="date" /> – <Timestamp value={c.last_utc ?? c.first_utc} zone={tz} style="date" />
                  </span>
                )}
              </li>
            ))}
          </ul>
        </InspectorSection>
      )}
      <InspectorSection title="Supporting records">
        {pages.data && (
          <p className={s.noteInline} data-testid="records-count">
            {pages.data.total} record{pages.data.total === 1 ? "" : "s"}
          </p>
        )}
        {pages.data && (
          <DataTable
            caption="Records behind this relationship"
            hideCaption
            columns={cols}
            rows={pages.data.rows as EdgeRecord[]}
            rowKey={(r) => `${r.role}:${r.item}`}
            onOpen={open}
            rowLabel={(r) => r.label}
            rowAttrs={(r) => ({ "data-record": `${r.fileId}:${r.label.split(" row ")[1] ?? ""}` })}
            empty="No records in this scope."
          />
        )}
        <PagedFoot state={pages.state} data={pages.data} more={pages.more} retry={pages.retry} />
      </InspectorSection>
      <InspectorSection title="Reference">
        <EvidenceRef value={x.edge_id} label="relationship id" />
      </InspectorSection>
    </div>
  );
}

function Relationships({
  focus,
  snapshot,
  edgeTypes,
  selected,
  onSelect,
}: {
  focus: string;
  snapshot: string;
  edgeTypes: string[];
  selected: string | null;
  onSelect: (x: CommunicationEdge) => void;
}) {
  const w = useWorkspace();
  const { caseData, loc, go } = w;
  const tz = loc.scope.tz;
  const sort = loc.params.sort ?? "evidence";
  const [q, setQ] = useState("");
  const [more, setMore] = useState<{ key: string; edges: CommunicationEdge[]; next: string | null } | null>(null);
  const [moreErr, setMoreErr] = useState("");
  const key = JSON.stringify([caseData.case_id, focus, loc.scope.fileIds, loc.scope.from, loc.scope.to, loc.scope.tz, loc.scope.assumed, edgeTypes, sort, q.trim()]);
  const query = { focus, fileIds: loc.scope.fileIds, ...scopeBounds(loc.scope), includeAssumed: loc.scope.assumed, edgeTypes, sort, search: q.trim() || undefined, limit: 50 };
  const [state, retry] = useLoad<CommunicationEdgesPage>(
    key,
    () => api.communicationEdges(caseData.case_id, { ...query, snapshotId: w.pin.current ?? snapshot }),
    "The edge table could not be read.",
  );
  const data = shown(state);
  useEffect(() => setMore(null), [key]);
  const extra = more && more.key === key ? more : null;
  const edges = [...(data?.edges ?? []), ...(extra?.edges ?? [])];
  const next = extra ? extra.next : (data?.next_cursor ?? null);
  const loadMore = async () => {
    if (!next) return;
    try {
      const p = await api.communicationEdges(caseData.case_id, { ...query, cursor: next, snapshotId: w.pin.current ?? snapshot });
      setMore((cur) => ({ key, edges: [...(cur && cur.key === key ? cur.edges : []), ...p.edges], next: p.next_cursor ?? null }));
    } catch (err) {
      setMoreErr(errorText(err, "The next page could not be read."));
    }
  };
  const cols: Column<CommunicationEdge>[] = [
    {
      id: "type",
      header: "Relationship",
      cell: (x) => (
        <span className={s.typeCell}>
          <TypeSwatch t={x.edge_type} /> {TYPE[x.edge_type]}
        </span>
      ),
      width: "130px",
    },
    { id: "dir", header: "Direction", cell: (x) => DIR[x.direction], nowrap: true, width: "140px" },
    {
      id: "acc",
      header: "Account",
      cell: (x) => (
        <>
          <span className={s.who}>{x.neighbor.label}</span> <span className={s.mono}>{x.neighbor.file_id}</span>
        </>
      ),
    },
    {
      id: "n",
      header: "Count",
      align: "end",
      width: "120px",
      cell: (x) => (
        <>
          {x.count} <span className={s.muted}>{unit(x)}</span>
        </>
      ),
    },
    { id: "rec", header: "Records", cell: (x) => x.n_records, align: "end", width: "80px" },
    {
      id: "when",
      header: "First – last",
      cell: (x) =>
        x.first_utc ? (
          <span className={s.span2}>
            <Timestamp value={x.first_utc} zone={tz} style="short" />
            <Timestamp value={x.last_utc ?? x.first_utc} zone={tz} style="short" />
          </span>
        ) : (
          <span className={s.muted}>no dated record</span>
        ),
    },
    {
      id: "notes",
      header: "Time notes",
      width: "130px",
      cell: (x) => (
        <span className={s.notes}>
          {[x.n_time_assumed ? `${x.n_time_assumed} assumed` : "", x.n_time_unknown ? `${x.n_time_unknown} no time` : ""].filter(Boolean).join(" · ") || "none"}
        </span>
      ),
    },
  ];
  return (
    <Panel
      title="Relationships"
      titleId="edges-h"
      data-testid="edge-table"
      flush
      meta={data && `${data.n_edges} observed`}
      help={
        <HelpTip title="Relationships">
          Every observed edge of the focus account, one per row: its type, direction and count. Select a row to see its basis and supporting records in the
          inspector; Enter opens it too. The diagram below draws the same edges.
        </HelpTip>
      }
    >
      <FilterBar
        query={q}
        onQuery={setQ}
        placeholder="Search accounts"
        queryLabel="Search the edge table"
        count={data ? `${edges.length} of ${data.n_edges}` : undefined}
        active={!!q}
        onReset={() => setQ("")}
      >
        <label className={s.inline}>
          <span className={s.muted}>Sort</span>
          <select className={u.input} aria-label="Sort" value={sort} onChange={(x) => go({ merge: { sort: x.target.value === "evidence" ? undefined : x.target.value } })}>
            <option value="evidence">Evidence type</option>
            <option value="count">Count</option>
            <option value="recent">Most recent</option>
          </select>
        </label>
      </FilterBar>
      <LoadState state={state} what="edge table" onRetry={retry} />
      {data && (
        <DataTable
          caption="Observed edges"
          hideCaption
          columns={cols}
          rows={edges}
          rowKey={(x) => x.edge_id}
          activeKey={selected}
          onActiveChange={(_k, x) => x && x.edge_id !== selected && onSelect(x)}
          onOpen={(x) => x.edge_id !== selected && onSelect(x)}
          rowLabel={(x) => `Evidence for ${edgeName(x)}`}
          rowAttrs={(x) => ({ "data-edge": x.edge_type, "data-edge-id": x.edge_id })}
          empty={<span data-state="empty">{q.trim() ? "No edge matches this search." : "No observed edges of the chosen types in this scope."}</span>}
        />
      )}
      {next && (
        <div className={s.pad}>
          <Button small onClick={() => void loadMore()}>
            Show more ({(data?.n_edges ?? 0) - edges.length} left)
          </Button>
        </div>
      )}
      {moreErr && (
        <p className={s.alert} role="alert">
          {moreErr}
        </p>
      )}
    </Panel>
  );
}

/** Account links the examiner (or a suggestion) asserted: never observed edges. */
function Assertions({ focusLabel }: { focusLabel: { label: string; fileId: string } | null }) {
  const { caseData } = useWorkspace();
  const links = caseData.links.filter(
    (l) => !focusLabel || [l.a, l.b].some((c) => c.file_id === focusLabel.fileId && c.account === focusLabel.label),
  );
  type L = (typeof links)[number];
  const cols: Column<L>[] = [
    { id: "a", header: "Account", cell: (l) => <span className={s.mono}>{`${l.a.file_id} ${l.a.account}`}</span> },
    { id: "b", header: "Linked to", cell: (l) => <span className={s.mono}>{`${l.b.file_id} ${l.b.account}`}</span> },
    { id: "src", header: "Asserted by", cell: (l) => (l.source === "examiner" ? "You (examiner)" : "Suggestion, not confirmed"), width: "190px" },
    {
      id: "basis",
      header: "Basis",
      cell: (l) => (
        <>
          {l.basis ? BASIS[l.basis] ?? l.basis : "not recorded"}
          {l.basis_note && <span className={s.sub}>{l.basis_note}</span>}
        </>
      ),
    },
  ];
  return (
    <Panel
      title="Examiner assertions"
      titleId="assert-h"
      data-testid="assertions"
      flush
      meta={`${links.length}`}
      help={
        <HelpTip title="Examiner assertions">
          Account links recorded in the case record: your statement that two accounts belong together, or a suggestion you have not confirmed. They are kept
          apart from observed relationships and are never drawn as edges. Edit them in the case record.
        </HelpTip>
      }
      actions={
        <ButtonLink small variant="ghost" icon="external" href={`/workspace?case=${caseData.case_id}`}>
          Case record
        </ButtonLink>
      }
    >
      <DataTable
        caption="Account links asserted in the case record"
        hideCaption
        columns={cols}
        rows={links}
        rowKey={(l) => `${l.a.file_id}:${l.a.account}>${l.b.file_id}:${l.b.account}`}
        empty={focusLabel ? "No account link involves the focus account." : "No account links are recorded in this case."}
      />
    </Panel>
  );
}

export default function CommunicationsView() {
  const w = useWorkspace();
  const { caseData, loc, go, accounts } = w;
  const scope = loc.scope;
  const focus = loc.params.focus ?? (scope.accountRefs.length === 1 ? scope.accountRefs[0] : null) ?? null;
  const edgeTypes = (loc.params.et ?? DEFAULT_TYPES).split(",");
  const selected = loc.params.edge ?? null;
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const [diagram, setDiagram] = useState(true);
  const key = focus && !badDates ? JSON.stringify([caseData.case_id, focus, scope.fileIds, scope.from, scope.to, scope.tz, scope.assumed, edgeTypes]) : null;
  const [state, retry] = useLoad<CaseCommunicationsResponse>(
    key,
    async () => {
      try {
        return await api.communications(caseData.case_id, {
          focus: focus ?? "",
          fileIds: scope.fileIds,
          ...scopeBounds(scope),
          includeAssumed: scope.assumed,
          edgeTypes,
          graphLimit: 50,
          snapshotId: w.pin.current ?? undefined,
        });
      } catch (err) {
        if (err instanceof ApiError && err.code === "unknown_account_ref")
          throw new ApiError(422, "The focus account is not in the selected exhibits. Choose another focus account.", "focus_not_in_scope");
        throw err;
      }
    },
    "The communications could not be read.",
  );
  const data = shown(state);
  const p = data?.result.payload;
  const all = useMemo(() => (p ? p.graph.flatMap((g) => g.edges) : []), [p]);
  const [picked, setPicked] = useState<CommunicationEdge | null>(null);
  const edge = (picked && picked.edge_id === selected ? picked : all.find((x) => x.edge_id === selected)) ?? null;
  const focusAcc = accounts?.list.find((a) => a.ref === focus) ?? null;

  const toggleType = (t: string) => {
    const next = edgeTypes.includes(t) ? edgeTypes.filter((x) => x !== t) : [...edgeTypes, t];
    const ordered = EDGE_TYPES.filter((x) => next.includes(x));
    if (!ordered.length) return;
    go({ merge: { et: ordered.join() === DEFAULT_TYPES ? undefined : ordered.join(), edge: undefined } });
  };
  const choose = (x: CommunicationEdge) => {
    setPicked(x);
    go({ merge: { edge: x.edge_id === selected ? undefined : x.edge_id } });
  };
  const setFocus = (ref: string) => go({ merge: { focus: ref, edge: undefined } }, true);

  if (!caseData.files.length)
    return (
      <div className={s.view}>
        <AvailabilityState kind="empty" title="No exhibits yet" data-state="empty">
          Add one to see its communications.
        </AvailabilityState>
      </div>
    );

  return (
    <div className={s.view}>
      <Panel
        title="Communications"
        titleId="comm-h"
        data-testid="communications"
        flush
        meta={data && p ? `${p.focus.label} · ${p.focus.file_id} · ${p.time_scope === "dated_range" ? "dated records in the range" : "all records, undated included"}` : undefined}
        help={
          <HelpTip title="Communications">
            Observed messages, listed recipients and replies around one account, per exhibit. An edge is not an association, a relationship or an identity
            finding. Accounts with the same name in different exhibits stay separate.
          </HelpTip>
        }
      >
        <div className={s.toolbar}>
          <FocusSelect focus={focus} onFocus={setFocus} />
          <span className={s.seg} role="group" aria-label="Edge types">
            {EDGE_TYPES.map((t) => (
              <button key={t} type="button" aria-pressed={edgeTypes.includes(t)} onClick={() => toggleType(t)}>
                {TYPE[t]}
                {t === "co_post" ? " (groups)" : ""}
              </button>
            ))}
          </span>
          {data && p?.time_scope === "dated_range" && <PolicyLabel label={data.time_policy.label} />}
        </div>
        {!focus && (
          <AvailabilityState kind="insufficient" title="Choose a focus account" inline data-state="no-focus">
            Choose a focus account to see the edges observed around it.
          </AvailabilityState>
        )}
        <LoadState state={state} what="communications view" onRetry={retry} />
        {data && p && (
          <>
            <PartialNote sources={data.sources} />
            <div className={s.pad}>
              <ul className={s.list} aria-label="Edge types in this scope">
                {p.edge_types
                  .filter((x) => x.requested)
                  .map((x) => (
                    <li key={x.edge_type} data-state={x.status === "unavailable" ? "edge-unavailable" : undefined}>
                      <span className={s.typeCell}>
                        <TypeSwatch t={x.edge_type} /> <b>{TYPE[x.edge_type]}</b>
                      </span>
                      <span className={x.status === "unavailable" ? s.muted : undefined}>
                        {x.status === "available" ? `${x.n_edges} edge${x.n_edges === 1 ? "" : "s"}` : `unavailable: ${REASON[x.reason ?? ""] ?? x.reason}`}
                      </span>
                    </li>
                  ))}
              </ul>
              <Facts
                items={[
                  [
                    "Focus records",
                    <span key="f">
                      {p.focus_counts.n_records}
                      {(p.focus_counts.n_time_assumed > 0 || p.focus_counts.n_time_unknown > 0) && (
                        <span className={s.sub}>
                          {p.focus_counts.n_time_assumed} assumed time, {p.focus_counts.n_time_unknown} no time
                        </span>
                      )}
                    </span>,
                  ],
                  [
                    "Replies (all exhibits)",
                    <span key="r">
                      {p.replies.n_resolved} resolved of {p.replies.n_reply_events}
                      <span className={s.sub}>
                        {p.replies.n_ambiguous} ambiguous, {p.replies.n_target_missing} target not in export, {p.replies.n_self_replies} to self
                      </span>
                    </span>,
                  ],
                  [
                    "Recipients",
                    <span key="c" data-state={p.recipients ? undefined : "recipients-unavailable"}>
                      {p.recipients ? (
                        <>
                          {p.recipients.n_with_recipients} of {p.recipients.n_focus_messages} focus messages list a readable recipient
                          <span className={s.sub}>
                            {p.recipients.n_unreadable_entries} unreadable entries (groups, malformed), {p.recipients.n_duplicate_entries} repeated,{" "}
                            {p.recipients.n_self_addressed} to self
                          </span>
                        </>
                      ) : (
                        "unavailable: the focus exhibit’s format doesn’t record recipients"
                      )}
                    </span>,
                  ],
                  [
                    "Direct",
                    <span key="d">
                      {p.direct.n_focus_messages} focus messages
                      <span className={s.sub}>
                        {p.direct.n_recipient_unobserved} with no observed recipient, {p.direct.n_conflicting_conversations} conflicting conversations
                      </span>
                    </span>,
                  ],
                ]}
              />
            </div>
            <details className={s.fold}>
              <summary>What each exhibit can show</summary>
              <DataTable
                caption="What each exhibit can show"
                hideCaption
                columns={[
                  { id: "f", header: "Exhibit", cell: (x) => `${x.file_id} ${PLATFORM[x.importer] ?? x.importer}` },
                  { id: "r", header: "Reply ids", cell: (x) => (x.capability?.reply_ids ? "yes" : "no") },
                  { id: "c", header: "Recipients", cell: (x) => (x.capability?.explicit_recipient ? "yes" : "no") },
                  { id: "k", header: "Conversation kind", cell: (x) => (x.conversation_kinds.length ? x.conversation_kinds.join(", ") : "not stated") },
                ]}
                rows={p.sources}
                rowKey={(x) => x.file_id}
              />
            </details>
          </>
        )}
      </Panel>

      {focus && data && <Relationships focus={focus} snapshot={data.snapshot.snapshot_id} edgeTypes={edgeTypes} selected={selected} onSelect={choose} />}

      {focus && data && (
        <Panel
          title="One-hop diagram"
          titleId="ego-h"
          flush
          data-testid="ego"
          help={
            <HelpTip title="One-hop diagram">
              The same edges as the table, drawn around the focus account (at most 50 neighbours; the rest are in the table). Line pattern is the type, the
              arrow the direction. Click a line or account to select it; the table is the keyboard path.
            </HelpTip>
          }
          actions={
            <Button small variant="ghost" aria-expanded={diagram} onClick={() => setDiagram((x) => !x)}>
              {diagram ? "Hide" : "Show"}
            </Button>
          }
        >
          {diagram && <EgoView data={data} selected={selected} onSelect={choose} />}
        </Panel>
      )}

      <Assertions focusLabel={focusAcc ? { label: focusAcc.label, fileId: focusAcc.fileId } : null} />
      <Contacts />

      {focus && data && edge && (
        <Inspector
          title={`${TYPE[edge.edge_type]} · ${edge.neighbor.label}`}
          subtitle={`Communications · ${DIR[edge.direction]}`}
          onClose={() => {
            const id = edge.edge_id;
            go({ merge: { edge: undefined } });
            const until = Date.now() + 3000;
            const refocus = () => {
              const row = document.querySelector<HTMLElement>(`[data-edge-id="${id}"]`);
              if (row) row.focus();
              else if (Date.now() < until) requestAnimationFrame(refocus);
            };
            requestAnimationFrame(refocus);
          }}
        >
          <EdgeEvidence key={edge.edge_id} edge={edge} focus={focus} snapshot={data.snapshot.snapshot_id} onFocus={setFocus} />
        </Inspector>
      )}
    </div>
  );
}

