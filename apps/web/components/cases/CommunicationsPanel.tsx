"use client";

// The Communications module: observed edges of one focus account (direct messages, explicit email recipients, replies
// and, when asked for, group co-posting), as the capped one-hop view, the complete paged table and an
// evidence drawer for the selected edge. Edge types an exhibit cannot produce are reported as
// unavailable with the reason, never guessed. Observations only: no association, relationship
// or identity conclusion. Records open in the Evidence tab (the audited message view).
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, api, errorText } from "@/lib/api/client";
import type { CaseCommunicationsResponse, CommunicationEdge, CommunicationEdgeRecordsPage, CommunicationEdgesPage } from "@/lib/api/types";
import { fmtDateTime, fmtDay, scopeBounds, zoneName } from "@/lib/caseScope";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { ContactsSection } from "./ContactsSection";
import { DASH, DIR, EgoView, TYPE } from "./EgoView";
import { LoadNote, ModuleHead, PartialNote, PolicyTag, RecordsTable, type RecordsPage } from "./ModuleParts";
import { shown, useLoad, useWorkspace } from "./workspace";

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
function recordNote(x: { outside_scope: boolean; header_fields: string[] }): string | undefined {
  if (x.outside_scope) return "outside the scope";
  return x.header_fields.length ? `listed in ${x.header_fields.join(", ")}` : undefined;
}
const unit = (x: CommunicationEdge) => (UNIT[x.count_unit] ?? [x.count_unit, x.count_unit])[x.count === 1 ? 0 : 1];

/** The focus account: one of the scope's accounts (exhibit-scoped: the same label in two
 *  exhibits is two accounts), grouped by exhibit. */
function FocusSelect({ focus, onFocus }: { focus: string | null; onFocus: (ref: string) => void }) {
  const { caseData, loc, accounts } = useWorkspace();
  const files = loc.scope.fileIds.length ? caseData.files.filter((f) => loc.scope.fileIds.includes(f.file_id)) : caseData.files;
  return (
    <label className={m.inline}>
      <span className={m.muted}>Focus account</span>
      <select aria-label="Focus account" value={focus ?? ""} onChange={(x) => x.target.value && onFocus(x.target.value)}>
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

function EdgeDrawer({
  edge,
  focus,
  snapshot,
  reveal,
  onClose,
}: {
  edge: CommunicationEdge;
  focus: string;
  snapshot: string;
  reveal: boolean;
  onClose: () => void;
}) {
  const w = useWorkspace();
  const box = useRef<HTMLElement>(null);
  // Opened from the table below: bring the drawer into view (the table keeps the focus).
  useEffect(() => {
    const el = box.current;
    if (!reveal || !el) return;
    const r = el.getBoundingClientRect();
    if (r.top < 0 || r.top > window.innerHeight - 120) el.scrollIntoView({ block: "start" });
  }, [reveal]);
  const { caseData, loc, go } = w;
  const tz = loc.scope.tz;
  const [info, setInfo] = useState<CommunicationEdgeRecordsPage | null>(null);
  const load = useCallback(
    async (cursor: string | null): Promise<RecordsPage> => {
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
        rows: r.records.map((x) => ({ ev: x.event, role: ROLE[x.role] ?? x.role, note: recordNote(x) })),
        total: r.n_records,
        next: r.next_cursor ?? null,
      };
    },
    [caseData.case_id, edge.edge_id, focus, loc.scope, snapshot, w.pin],
  );
  const x = info?.edge ?? edge;
  return (
    <section ref={box} className={`${m.card} ${m.drawer}`} aria-labelledby="edge-h" data-testid="edge-drawer">
      <ModuleHead id="edge-h" title="Edge evidence">
        <button type="button" className={m.link} onClick={onClose}>
          Close
        </button>
      </ModuleHead>
      <dl className={e.meta}>
        <dt>Type</dt>
        <dd>
          <TypeSwatch t={x.edge_type} /> {TYPE[x.edge_type]}
        </dd>
        <dt>Direction</dt>
        <dd>{DIR[x.direction]}</dd>
        <dt>Account</dt>
        <dd>
          {x.neighbor.label} <span className={v.ex}>{x.neighbor.file_id}</span>{" "}
          <button type="button" className={m.link} onClick={() => go({ merge: { focus: x.neighbor.account.account_ref, edge: undefined } }, true)}>
            Make focus
          </button>
        </dd>
        <dt>Count</dt>
        <dd>
          {x.count} {unit(x)} · {x.n_records} record{x.n_records === 1 ? "" : "s"}
          {x.n_focus_posts != null && (
            <span className={e.sub}>
              focus posted {x.n_focus_posts}, account posted {x.n_neighbor_posts}
            </span>
          )}
        </dd>
        {x.header_fields.length > 0 && (
          <>
            <dt>Header field</dt>
            <dd>{x.header_fields.join(", ")}</dd>
          </>
        )}
        <dt>Observed</dt>
        <dd>
          {x.first_utc ? `${fmtDateTime(x.first_utc, tz)} – ${fmtDateTime(x.last_utc ?? x.first_utc, tz)}` : "no dated record"}
          <span className={e.sub}>{zoneName(tz)}</span>
        </dd>
        {(x.n_time_assumed > 0 || x.n_time_unknown > 0 || x.n_parents_outside_scope > 0) && (
          <>
            <dt>Caveats</dt>
            <dd>
              {[
                x.n_time_assumed ? `${x.n_time_assumed} with assumed time` : "",
                x.n_time_unknown ? `${x.n_time_unknown} with no time` : "",
                x.n_parents_outside_scope ? `${x.n_parents_outside_scope} replied-to record outside the scope` : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            </dd>
          </>
        )}
      </dl>
      {info?.conversations && info.conversations.length > 0 && (
        <details className={m.fold} open>
          <summary>
            Shared conversations ({info.n_conversations})
          </summary>
          <ul className={m.rules}>
            {info.conversations.map((c) => (
              <li key={c.conversation.conversation_ref}>
                <span className={m.mono}>{c.conversation.conversation_ref.slice(0, 8)}</span> · focus {c.n_focus_posts}, account{" "}
                {c.n_neighbor_posts}
                {c.first_utc && ` · ${fmtDay(c.first_utc, tz)} – ${fmtDay(c.last_utc ?? c.first_utc, tz)}`}
              </li>
            ))}
          </ul>
        </details>
      )}
      <RecordsTable label="Records behind this edge" stateKey={JSON.stringify([x.edge_id, focus, loc.scope, w.epoch])} load={load} />
    </section>
  );
}

function TypeSwatch({ t }: { t: string }) {
  return (
    <svg width="22" height="8" aria-hidden className={m.swatch}>
      <line x1="0" y1="4" x2="22" y2="4" className={m.egoEdge} strokeDasharray={DASH[t]} />
    </svg>
  );
}

function EdgeTable({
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

  return (
    <section className={m.card} aria-labelledby="edges-h" data-testid="edge-table">
      <ModuleHead id="edges-h" title="Edges" meta={data && `${data.n_edges} observed`}>
        <label className={m.inline}>
          <span className={m.srOnly}>Search the edge table</span>
          <input type="search" placeholder="Search accounts" value={q} onChange={(x) => setQ(x.target.value)} className={m.search} />
        </label>
        <label className={m.inline}>
          <span className={m.muted}>Sort</span>
          <select aria-label="Sort" value={sort} onChange={(x) => go({ merge: { sort: x.target.value === "evidence" ? undefined : x.target.value } })}>
            <option value="evidence">Evidence type</option>
            <option value="count">Count</option>
            <option value="recent">Most recent</option>
          </select>
        </label>
      </ModuleHead>
      <LoadNote state={state} what="edge table" onRetry={retry} />
      {data &&
        (edges.length ? (
          <div className={m.tableWrap}>
            <table className={m.table} aria-label="Observed edges">
              <thead>
                <tr>
                  <th scope="col">Type</th>
                  <th scope="col">Direction</th>
                  <th scope="col">Account</th>
                  <th scope="col" className={m.right}>
                    Count
                  </th>
                  <th scope="col" className={m.right}>
                    Records
                  </th>
                  <th scope="col">First – last ({zoneName(tz)})</th>
                  <th scope="col">Time notes</th>
                  <th scope="col">
                    <span className={m.srOnly}>Evidence</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {edges.map((x) => (
                  <tr key={x.edge_id} aria-selected={x.edge_id === selected} className={x.edge_id === selected ? m.rowSel : undefined} data-edge={x.edge_type}>
                    <td className={m.nowrap}>
                      <TypeSwatch t={x.edge_type} /> {TYPE[x.edge_type]}
                    </td>
                    <td className={m.nowrap}>{DIR[x.direction]}</td>
                    <td className={`${m.who} ${m.nowrap}`}>
                      {x.neighbor.label} <span className={v.ex}>{x.neighbor.file_id}</span>
                    </td>
                    <td className={m.num}>
                      {x.count} <span className={m.small}>{unit(x)}</span>
                    </td>
                    <td className={m.num}>{x.n_records}</td>
                    <td>
                      {x.first_utc ? (
                        <>
                          <span className={m.nowrap}>{fmtDateTime(x.first_utc, tz)}</span> –{" "}
                          <span className={m.nowrap}>{fmtDateTime(x.last_utc ?? x.first_utc, tz)}</span>
                        </>
                      ) : (
                        "–"
                      )}
                    </td>
                    <td className={m.small}>
                      {[x.n_time_assumed ? `${x.n_time_assumed} assumed` : "", x.n_time_unknown ? `${x.n_time_unknown} no time` : ""].filter(Boolean).join(" · ") || "–"}
                    </td>
                    <td className={m.right}>
                      <button
                        type="button"
                        className={m.link}
                        aria-pressed={x.edge_id === selected}
                        data-edge-button={x.edge_id}
                        aria-label={`Evidence for ${TYPE[x.edge_type]} ${DIR[x.direction]} with ${x.neighbor.label}`}
                        onClick={() => onSelect(x)}
                      >
                        Evidence
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className={m.muted} data-state="empty">
            {q.trim() ? "No edge matches this search." : "No observed edges of the chosen types in this scope."}
          </p>
        ))}
      {next && (
        <button type="button" className={e.more} onClick={() => void loadMore()}>
          Show more ({(data?.n_edges ?? 0) - edges.length} left)
        </button>
      )}
      {moreErr && (
        <p className={e.warn} role="alert">
          {moreErr}
        </p>
      )}
    </section>
  );
}

export function CommunicationsPanel() {
  const w = useWorkspace();
  const { caseData, loc, go } = w;
  const scope = loc.scope;
  const focus = loc.params.focus ?? (scope.accountRefs.length === 1 ? scope.accountRefs[0] : null) ?? null;
  const edgeTypes = (loc.params.et ?? DEFAULT_TYPES).split(",");
  const selected = loc.params.edge ?? null;
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const key =
    focus && !badDates ? JSON.stringify([caseData.case_id, focus, scope.fileIds, scope.from, scope.to, scope.tz, scope.assumed, edgeTypes]) : null;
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
  const all = p ? p.graph.flatMap((g) => g.edges) : [];
  const [picked, setPicked] = useState<CommunicationEdge | null>(null);
  const edge = (picked && picked.edge_id === selected ? picked : all.find((x) => x.edge_id === selected)) ?? null;

  const toggleType = (t: string) => {
    const next = edgeTypes.includes(t) ? edgeTypes.filter((x) => x !== t) : [...edgeTypes, t];
    const ordered = EDGE_TYPES.filter((x) => next.includes(x));
    if (!ordered.length) return;
    go({ merge: { et: ordered.join() === DEFAULT_TYPES ? undefined : ordered.join(), edge: undefined } });
  };
  const [reveal, setReveal] = useState(false);
  const choose = (x: CommunicationEdge, fromTable = false) => {
    setPicked(x);
    setReveal(fromTable);
    go({ merge: { edge: x.edge_id === selected ? undefined : x.edge_id } });
  };

  if (!caseData.files.length)
    return (
      <section className={m.card}>
        <p className={e.state} data-state="empty">
          No exhibits yet. Add one to see its communications.
        </p>
      </section>
    );

  return (
    <div className={m.comms}>
      <div className={m.commsMain}>
        <section className={m.card} aria-labelledby="comm-h" data-testid="communications">
          <ModuleHead
            id="comm-h"
            title="Communications"
            meta={
              data &&
              p && (
                <>
                  {p.focus.label} · {p.focus.file_id} · {p.time_scope === "dated_range" ? "dated records in the range" : "all records, undated included"}
                  {p.time_scope === "dated_range" && <PolicyTag label={data.time_policy.label} />}
                </>
              )
            }
          >
            <FocusSelect focus={focus} onFocus={(ref) => go({ merge: { focus: ref, edge: undefined } }, true)} />
            <span className={m.segGroup} role="group" aria-label="Edge types">
              {EDGE_TYPES.map((t) => (
                <button key={t} type="button" className={m.seg} aria-pressed={edgeTypes.includes(t)} onClick={() => toggleType(t)}>
                  {TYPE[t]}
                  {t === "co_post" ? " (groups)" : ""}
                </button>
              ))}
            </span>
          </ModuleHead>
          {!focus && (
            <p className={e.state} data-state="no-focus">
              Choose a focus account to see the edges observed around it.
            </p>
          )}
          <LoadNote state={state} what="communications view" onRetry={retry} />
          {data && p && (
            <>
              <PartialNote sources={data.sources} />
              <ul className={m.typeStatus} aria-label="Edge types in this scope">
                {p.edge_types
                  .filter((x) => x.requested)
                  .map((x) => (
                    <li key={x.edge_type} data-state={x.status === "unavailable" ? "edge-unavailable" : undefined}>
                      <TypeSwatch t={x.edge_type} /> <b>{TYPE[x.edge_type]}</b>{" "}
                      {x.status === "available" ? `${x.n_edges} edge${x.n_edges === 1 ? "" : "s"}` : `unavailable: ${REASON[x.reason ?? ""] ?? x.reason}`}
                    </li>
                  ))}
              </ul>
              <div className={m.egoRow}>
                <EgoView data={data} selected={selected} onSelect={choose} />
                <dl className={`${e.meta} ${m.egoFacts}`}>
                  <dt>Focus records</dt>
                  <dd>
                    {p.focus_counts.n_records}
                    {(p.focus_counts.n_time_assumed > 0 || p.focus_counts.n_time_unknown > 0) && (
                      <span className={e.sub}>
                        {p.focus_counts.n_time_assumed} assumed time, {p.focus_counts.n_time_unknown} no time
                      </span>
                    )}
                  </dd>
                  <dt>Replies (all exhibits)</dt>
                  <dd>
                    {p.replies.n_resolved} resolved of {p.replies.n_reply_events}
                    <span className={e.sub}>
                      {p.replies.n_ambiguous} ambiguous, {p.replies.n_target_missing} target not in export, {p.replies.n_self_replies} to self
                    </span>
                  </dd>
                  <dt>Recipients</dt>
                  <dd data-state={p.recipients ? undefined : "recipients-unavailable"}>
                    {p.recipients ? (
                      <>
                        {p.recipients.n_with_recipients} of {p.recipients.n_focus_messages} focus messages list a readable recipient
                        <span className={e.sub}>
                          {p.recipients.n_unreadable_entries} unreadable entries (groups, malformed), {p.recipients.n_duplicate_entries} repeated, {p.recipients.n_self_addressed} to self
                        </span>
                      </>
                    ) : (
                      "unavailable: the focus exhibit’s format doesn’t record recipients"
                    )}
                  </dd>
                  <dt>Direct</dt>
                  <dd>
                    {p.direct.n_focus_messages} focus messages
                    <span className={e.sub}>
                      {p.direct.n_recipient_unobserved} with no observed recipient, {p.direct.n_conflicting_conversations} conflicting conversations
                    </span>
                  </dd>
                </dl>
              </div>
              <details className={m.fold}>
                <summary>What each exhibit can show</summary>
                <table className={m.table} aria-label="What each exhibit can show">
                  <thead>
                    <tr>
                      <th scope="col">Exhibit</th>
                      <th scope="col">Reply ids</th>
                      <th scope="col">Recipients</th>
                      <th scope="col">Conversation kind</th>
                    </tr>
                  </thead>
                  <tbody>
                    {p.sources.map((s) => (
                      <tr key={s.file_id}>
                        <td>
                          <span className={v.ex}>{s.file_id}</span> {PLATFORM[s.importer] ?? s.importer}
                        </td>
                        <td>{s.capability?.reply_ids ? "yes" : "no"}</td>
                        <td>{s.capability?.explicit_recipient ? "yes" : "no"}</td>
                        <td>{s.conversation_kinds.length ? s.conversation_kinds.join(", ") : "not stated"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
              <p className={m.foot}>
                Observed messages, listed recipients and replies only. An edge is not an association, a relationship or an identity finding.
              </p>
            </>
          )}
        </section>
        {focus && data && edge && (
          <EdgeDrawer
            key={edge.edge_id}
            edge={edge}
            focus={focus}
            snapshot={data.snapshot.snapshot_id}
            reveal={reveal}
            onClose={() => {
              // Focus goes back to the edge's Evidence button, not to the page.
              const id = edge.edge_id;
              go({ merge: { edge: undefined } });
              // The edge table may still be reading its page (after Back): wait for the button.
              const until = Date.now() + 3000;
              const refocus = () => {
                const b = document.querySelector<HTMLElement>(`[data-edge-button="${id}"]`);
                if (b) b.focus();
                else if (Date.now() < until) requestAnimationFrame(refocus);
              };
              requestAnimationFrame(refocus);
            }}
          />
        )}
        {focus && data && <EdgeTable focus={focus} snapshot={data.snapshot.snapshot_id} edgeTypes={edgeTypes} selected={selected} onSelect={(x) => choose(x, true)} />}
        <ContactsSection />
      </div>
    </div>
  );
}
