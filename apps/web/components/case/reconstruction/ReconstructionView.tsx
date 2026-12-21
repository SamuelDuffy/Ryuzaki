"use client";

// Analysis > Event reconstruction (Phase 08, experimental). Overlapping exports of one
// conversation reconciled into a partial chronology. What each export observed stays separate
// from what is inferred: the counts panel states the observations (as the Timeline counts them),
// the sequence is an inferred order that is never added to the Timeline. A shared id whose
// content or time differs is a conflict, never combined; equal content without a shared id is a
// possible duplicate the examiner decides (recorded, withdrawable); an undated record is bounded
// only by cited rows; a missing reply target stays missing.
//
// Layout (lane pattern): notice, the exports read (setup), the sequence table, the selected
// record's occurrences and checks in the inspector. URL state: `rf` filter, `m` the selected
// record's first occurrence (the same message selection the Timeline marks). Metadata only:
// occurrences open their text through the audited Evidence view.
import { useMemo, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import {
  reconstructionApi,
  type CaseReconstruction,
  type DecisionBasis,
  type ReconstructedRecord,
  type ReconstructionPayload,
} from "@/lib/api/reconstruction";
import type { MessageRef } from "@/lib/api/types";
import { excludesMessages } from "@/lib/caseScope";
import { messageParam, refKey } from "@/lib/evidenceView";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  Button,
  DataTable,
  Facts,
  FilterBar,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  type Column,
} from "@/components/ui";
import { ErrorLine, ExamPage, Inconclusive, LoadState, ModuleNotice, Note, Provenance, examClass as x, saveBlob } from "../examine/ExamParts";
import r from "./reconstruction.module.css";

type Filter = "all" | "conflicts" | "missing" | "duplicates" | "undated" | "joined";
const FILTERS: [Filter, string][] = [
  ["all", "All records"],
  ["conflicts", "Conflicts"],
  ["missing", "Missing reply targets"],
  ["duplicates", "Possible duplicates"],
  ["undated", "Undated"],
  ["joined", "Joined across exports"],
];
export const BASES: [DecisionBasis, string][] = [
  ["examiner_knowledge", "Examiner knowledge"],
  ["acquisition_record", "Acquisition record"],
  ["case_documents", "Case documents"],
  ["other", "Other"],
];
const STATUS: Record<ReconstructedRecord["kind"], string> = {
  single: "Observed in one export",
  combined: "Joined: same message id, checks agree",
  conflict: "Conflict: same message id",
  examiner_combined: "Joined by your decision",
  examiner_split: "Separated by your decision",
};
const CHECK: Record<string, string> = {
  native_id: "message id",
  payload: "content",
  time: "time",
  account: "account",
  reply_target: "reply target",
  one_per_exhibit: "one copy per export",
};
const RESULT: Record<string, string> = { agree: "agrees", differ: "differs", not_comparable: "not comparable" };
const WITHHELD: Record<string, string> = {
  no_chronological_source: "Not inferred: no export holding it has its dated rows in time order",
  no_dated_neighbour: "Not inferred: no dated row near it",
  bounds_disagree: "Not inferred: the exports' bounds disagree",
  source_unavailable: "Not inferred: an export can't be read",
};
const STALE: Record<string, string> = {
  source_deleted: "Not applied: an exhibit was removed",
  revision_incompatible: "Not applied: an exhibit changed",
};
const ORDER: Record<string, string> = {
  chronological: "Dated rows in time order",
  not_chronological: "Dated rows out of time order",
  undetermined: "Fewer than two dated rows",
};
const NAMESPACE: Record<string, string> = {
  grounded: "Conversation id read from the export",
  no_conversation_id: "Message ids not tied to a stated conversation",
  format_not_supported: "No message ids to join on",
  unavailable: "Can't be read",
};
// Per-format wording of the identity rule (ryuzaki_core.reconstruction.read_namespaces).
const NAMESPACE_BY_FORMAT: Record<string, Partial<Record<string, string>>> = {
  email: { grounded: "Thread read from each message's headers" },
  telegram: { no_conversation_id: "Ids numbered per account in this chat type" },
};
const namespaceText = (e: { state: string; importer: string }) => NAMESPACE_BY_FORMAT[e.importer]?.[e.state] ?? NAMESPACE[e.state] ?? e.state;
const at = (m: MessageRef) => `${m.file_id} row ${m.row_index}`;
const n = (v: number) => v.toLocaleString("en-GB");

function knownText(rec: ReconstructedRecord): string {
  const t = rec.time;
  if (t.status === "explicit") return "Stated with an offset";
  if (t.status === "assumed") return "Assumed: no zone in the export";
  if (t.status === "conflicting") return "Exports disagree";
  if (t.status === "bounded") return "Inferred from row order";
  return WITHHELD[t.withheld ?? ""] ?? "Unknown";
}

/** The time cell: one instant per line, each with its zone; never wrapped mid-value. */
function TimeCell({ rec, tz }: { rec: ReconstructedRecord; tz: string }) {
  const t = rec.time;
  const ts = (v: string | null | undefined, assumed = false) => <Timestamp value={v ?? null} zone={tz} assumed={assumed} style="seconds" />;
  if (t.status === "explicit") return ts(t.earliest);
  if (t.status === "assumed") return ts(t.earliest, true);
  if (t.status === "conflicting")
    return (
      <span className={r.time}>
        {ts(t.earliest)}
        <span className={r.timeSub}>to {ts(t.latest)}</span>
      </span>
    );
  if (t.status !== "bounded") return <span className={x.muted}>Undated</span>;
  if (t.earliest && t.latest)
    return (
      <span className={r.time}>
        <span>after {ts(t.earliest)}</span>
        <span className={r.timeSub}>before {ts(t.latest)}</span>
      </span>
    );
  return t.earliest ? <span>after {ts(t.earliest)}</span> : <span>before {ts(t.latest)}</span>;
}

function replyText(rec: ReconstructedRecord, pos: Map<string, number>): string {
  const y = rec.reply;
  if (!y) return "–";
  if (y.status === "target_missing") return "Target missing from every export";
  if (y.status === "ambiguous") return "Ambiguous target";
  const p = pos.get(y.target_record_id ?? "");
  const parts = [`To #${(p ?? 0) + 1}`, y.status === "resolved_across_exhibits" ? "in another export (inferred)" : "same export"];
  if (y.target_conflicting) parts.push("target in conflict");
  if (y.after_target === false) parts.push("dated before its target");
  return parts.join(", ");
}

function statusText(rec: ReconstructedRecord, dup: boolean): string {
  let s = STATUS[rec.kind];
  if (rec.kind === "conflict") {
    const d = rec.checks.filter((c) => c.result === "differ").map((c) => CHECK[c.name]);
    s += `: ${d.join(", ")} differ${d.length === 1 ? "s" : ""}`;
  }
  return dup ? `${s}; possible duplicate` : s;
}

/** A decision on occurrences: its basis, then the action. Recorded in the case history. */
function Decide({ label, onDecide }: { label: string; onDecide: (b: DecisionBasis) => void }) {
  const [basis, setBasis] = useState<DecisionBasis>("examiner_knowledge");
  return (
    <span className={x.cellControls}>
      <select className={x.cellInput} aria-label={`Basis: ${label}`} value={basis} onChange={(e) => setBasis(e.target.value as DecisionBasis)}>
        {BASES.map(([k, t]) => (
          <option key={k} value={k}>
            {t}
          </option>
        ))}
      </select>
      <Button small onClick={() => onDecide(basis)}>
        {label}
      </Button>
    </span>
  );
}

function CountsPanel({ p }: { p: ReconstructionPayload }) {
  const c = p.counts;
  const rows: [string, number][] = [
    ["Messages observed in the exports (as the Timeline counts them)", c.n_observations],
    ["Records in the reconstructed sequence", c.n_records],
    ["Joined across exports: same message id, every check agrees", c.n_combined],
    ["Conflicts: same message id, a check differs", c.n_conflict],
    ["Decided by you", c.n_examiner],
    ["Possible duplicates: same content, no shared id", c.n_possible_duplicates],
    ["Undated records", c.n_time_unknown],
    ["Records bounded by row order", c.n_time_bounded],
    ["Replies linked to a message in another export", c.n_replies_across],
    ["Reply targets missing from every export", c.n_replies_missing],
    ["Row pairs in a different order in two exports", c.n_order_conflicts],
  ];
  return (
    <Panel
      title="Observed and reconstructed"
      titleId="recon-counts-h"
      flush
      help={
        <HelpTip title="Observed and reconstructed">
          The first row is what the exports observed, exactly as the Timeline counts it. Every other row describes the inferred sequence, which is kept
          apart and never added to the Timeline.
        </HelpTip>
      }
    >
      <table className={r.kv} aria-label="Observed and reconstructed counts" data-testid="reconstruction-counts">
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k}>
              <th scope="row">{k}</th>
              <td>{n(v)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

type ExportRow = ReconstructionPayload["exhibits"][number];
const EXPORT_COLS: Column<ExportRow>[] = [
  { id: "ex", header: "Exhibit", cell: (e) => <span className={x.mono}>{e.file_id}</span>, sortValue: (e) => e.file_id, width: "72px" },
  { id: "fmt", header: "Format", cell: (e) => e.importer, width: "90px" },
  {
    id: "conv",
    header: "Conversation",
    cell: (e) => (
      <>
        {namespaceText(e)}
        {e.namespace && <span className={x.sub}>{e.namespace}</span>}
      </>
    ),
  },
  { id: "n", header: "Messages", cell: (e) => n(e.n_messages), sortValue: (e) => e.n_messages, align: "end", width: "88px" },
  { id: "ids", header: "With message id", cell: (e) => n(e.n_native_ids), align: "end", width: "112px" },
  { id: "order", header: "Row order", cell: (e) => ORDER[e.source_order], width: "26%" },
];

function ExportsPanel({ p }: { p: ReconstructionPayload }) {
  return (
    <Panel
      title="Exports read"
      titleId="recon-exports-h"
      meta={`${p.exhibits.length}`}
      flush
      help={
        <HelpTip title="Exports read">
          The message exhibits in the scope. Exports are joined only by the same message id inside the same conversation, read from the export: a
          Discord channel id, a Telegram supergroup or channel id, or an email thread root from the message headers. Telegram personal chats and
          basic groups number their ids per account, and WhatsApp text exports have no message ids, so they join nothing. Narrow the exhibits in the filters column to reconcile fewer.
        </HelpTip>
      }
    >
      <div className={r.wrap}>
        <DataTable caption="Exports in this reconstruction" hideCaption columns={EXPORT_COLS} rows={p.exhibits} rowKey={(e) => e.file_id} />
      </div>
    </Panel>
  );
}

export default function ReconstructionView() {
  const w = useWorkspace();
  const { caseData, loc, pin } = w;
  const caseId = caseData.case_id;
  const fileIds = loc.scope.fileIds;
  const tz = loc.scope.tz;
  const filter = (loc.params.rf as Filter | undefined) ?? "all";
  const [bump, setBump] = useState(0);
  const [note, setNote] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const active = caseData.files.length > 0 && !excludesMessages(loc.scope);
  const [state, retry] = useLoad<CaseReconstruction>(
    active ? JSON.stringify([fileIds, bump]) : null,
    () => reconstructionApi.get(caseId, { fileIds, snapshotId: pin.current ?? undefined }),
    "The reconstruction could not be read.",
  );
  const data = shown(state);
  const res = data?.result;
  const p = res?.payload ?? null;
  const labels = useMemo(() => new Map((w.accounts?.list ?? []).map((a) => [a.ref, a.label])), [w.accounts]);
  const pos = useMemo(() => new Map((p?.records ?? []).map((x) => [x.record_id, x.position])), [p]);
  const dupRecords = useMemo(
    () => new Set((p?.possible_duplicates ?? []).filter((d) => d.status === "unresolved").flatMap((d) => d.record_ids)),
    [p],
  );

  const decide = async (kind: "same_record" | "distinct_records", refs: MessageRef[], basis: DecisionBasis) => {
    setErr(null);
    try {
      await reconstructionApi.decide(caseId, { kind, refs, basis });
      setNote("Decision recorded in the case history.");
      setBump((v) => v + 1);
    } catch (e) {
      setErr(errorText(e, "The decision could not be recorded."));
    }
  };
  const withdraw = async (id: string) => {
    setErr(null);
    try {
      await reconstructionApi.withdraw(caseId, id);
      setNote("Decision withdrawn. Recorded in the case history.");
      setBump((v) => v + 1);
    } catch (e) {
      setErr(errorText(e, "The decision could not be withdrawn."));
    }
  };
  const exportIt = async () => {
    if (!data || !res) return;
    setErr(null);
    try {
      const blob = await api.exportCase(caseId, {
        snapshot_id: data.snapshot.snapshot_id,
        items: [{ kind: "reconstruction", file_ids: fileIds, result_id: res.result_id }],
      });
      const sha = (JSON.parse(await blob.text()) as { document_sha256: string }).document_sha256;
      saveBlob(`ryuzaki-export-${caseId.slice(0, 8)}-${sha.slice(0, 12)}.json`, blob);
      setNote(`Exported the reconstruction refs and chronology constraints (document ${sha.slice(0, 12)}). Recorded in the case history.`);
    } catch (e) {
      setErr(errorText(e, "The export could not be made."));
    }
  };

  const rows = (p?.records ?? []).filter((rec) => {
    if (filter === "conflicts") return rec.kind === "conflict" || rec.time.status === "conflicting";
    if (filter === "missing") return rec.reply?.status === "target_missing" || rec.reply?.status === "ambiguous";
    if (filter === "duplicates") return dupRecords.has(rec.record_id);
    if (filter === "undated") return rec.time.status === "unknown" || rec.time.status === "bounded";
    if (filter === "joined") return rec.exhibits.length > 1;
    return true;
  });
  const selected = loc.params.m;
  const current = selected ? (p?.records.find((rec) => rec.occurrences.some((o) => refKey(o.ref) === selected)) ?? null) : null;
  const select = (rec: ReconstructedRecord | null) => {
    const first = rec?.occurrences[0];
    w.go({ merge: first ? messageParam(first.ref) : { m: "" } });
  };

  const cols: Column<ReconstructedRecord>[] = [
    { id: "pos", header: "#", cell: (rec) => rec.position + 1, sortValue: (rec) => rec.position, align: "end", width: "52px" },
    { id: "time", header: "Time", cell: (rec) => <TimeCell rec={rec} tz={tz} />, sortValue: (rec) => rec.time.earliest ?? rec.time.latest ?? null, width: "216px" },
    { id: "known", header: "How the time is known", cell: knownText, width: "17%" },
    {
      id: "where",
      header: "Exhibit · row",
      cell: (rec) => (
        <span className={r.occ}>
          {rec.occurrences.map((o) => (
            <span key={refKey(o.ref)} className={x.nowrap}>
              <span className={x.mono}>{o.ref.file_id}</span> {o.ref.row_index}
            </span>
          ))}
        </span>
      ),
      width: "14%",
    },
    { id: "status", header: "Status", cell: (rec) => statusText(rec, dupRecords.has(rec.record_id)) },
    { id: "reply", header: "Reply", cell: (rec) => replyText(rec, pos), width: "18%" },
  ];

  if (!active)
    return (
      <AvailabilityState kind="empty" title="No message exhibits to reconcile.">
        Event reconstruction reads exports of conversations. Add two or more exports of one conversation.
      </AvailabilityState>
    );

  return (
    <ExamPage testId="reconstruction">
      <ModuleNotice id="reconstruction">
        The counts are the original observations; the sequence below is an inferred order, kept separate and never added to them.
      </ModuleNotice>
      <LoadState state={state} what="reconstruction" onRetry={retry} />
      <Note>{note}</Note>
      <ErrorLine>{err}</ErrorLine>
      {res && !p && res.reasons.includes("too_many_records") && (
        <AvailabilityState kind="insufficient" title="Too many messages to reconcile at once.">
          Choose fewer exhibits in the filters column.
        </AvailabilityState>
      )}
      {res?.status === "insufficient" && (
        <Inconclusive testId="reconstruction-inconclusive">
          {res.reasons.includes("no_message_exhibits")
            ? "No message exhibit is in scope."
            : "No two exports in scope share a conversation read from the export, so nothing was joined. Each record below is one export's own observation."}
        </Inconclusive>
      )}
      {res?.status === "partial" && (
        <AvailabilityState kind="insufficient" title="Some exhibits can't be read.">
          Their messages are not in this sequence.
        </AvailabilityState>
      )}
      {p && data && res && (
        <>
          <div className={x.cols}>
            <ExportsPanel p={p} />
            <CountsPanel p={p} />
          </div>
          <Panel
            title="Reconstructed sequence"
            titleId="recon-seq-h"
            meta="inferred order"
            flush
            help={
              <HelpTip title="Reconstructed sequence">
                <span>
                  An inferred order of the records, never a count. A joined record lists every check it rests on. A shared id whose content, time,
                  account or reply target differs is a conflict and is not combined. Same content without a shared id is a possible duplicate: never
                  joined unless you decide. An undated record is bounded by the dated rows next to it only in an export whose dated rows are in time
                  order (a moved undated row can make that bound wrong). Missing messages are never created. Distinct sources follow the dependency
                  graph: copies of one export are not independent.
                </span>
              </HelpTip>
            }
            actions={
              <Button small icon="external" onClick={() => void exportIt()}>
                Export refs and constraints
              </Button>
            }
          >
            <FilterBar
              count={<span data-testid="reconstruction-shown">{`${n(rows.length)} of ${n(p.records.length)} records`}</span>}
              active={filter !== "all"}
              onReset={() => w.go({ merge: { rf: "" } })}
            >
              <label className={r.show}>
                <span>Show</span>
                <select
                  className={x.cellInput}
                  aria-label="Show records"
                  value={filter}
                  onChange={(e) => w.go({ merge: { rf: e.target.value === "all" ? "" : e.target.value } })}
                >
                  {FILTERS.map(([k, t]) => (
                    <option key={k} value={k}>
                      {t}
                    </option>
                  ))}
                </select>
              </label>
            </FilterBar>
            <div className={r.wrap}>
              <DataTable
                caption="Reconstructed sequence"
                hideCaption
                columns={cols}
                rows={rows}
                rowKey={(rec) => rec.record_id}
                rowLabel={(rec) => `Record ${rec.position + 1}`}
                rowAttrs={(rec) => ({ "data-testid": "reconstruction-row", "data-kind": rec.kind })}
                activeKey={current?.record_id ?? null}
                onActiveChange={(_k, rec) => select(rec)}
                onOpen={(rec) => select(rec)}
                empty={<p className={x.pad}>No records in this view.</p>}
              />
            </div>
          </Panel>
          <Duplicates p={p} pos={pos} decide={(k, refs, b) => void decide(k, refs, b)} />
          <OrderConflicts p={p} pos={pos} />
          <Decisions p={p} onWithdraw={(id) => void withdraw(id)} />
          <Provenance
            items={[
              ["Result", <span key="r" className={x.mono} title={res.result_id}>{res.result_id.slice(0, 12)}</span>],
              ["Snapshot", <span key="s" className={x.mono} title={data.snapshot.snapshot_id}>{data.snapshot.snapshot_id.slice(0, 12)}</span>],
            ]}
          />
          {current && (
            <RecordInspector
              rec={current}
              tz={tz}
              selected={selected}
              label={(ref) => labels.get(ref) ?? "–"}
              dup={dupRecords.has(current.record_id)}
              pos={pos}
              onClose={() => select(null)}
              decide={(k, refs, b) => void decide(k, refs, b)}
            />
          )}
        </>
      )}
    </ExamPage>
  );
}

function RecordInspector({
  rec,
  tz,
  selected,
  label,
  dup,
  pos,
  onClose,
  decide,
}: {
  rec: ReconstructedRecord;
  tz: string;
  selected: string | undefined;
  label: (accountRef: string) => string;
  dup: boolean;
  pos: Map<string, number>;
  onClose: () => void;
  decide: (kind: "same_record" | "distinct_records", refs: MessageRef[], basis: DecisionBasis) => void;
}) {
  const w = useWorkspace();
  const t = rec.time;
  const differs = rec.sources.join() !== rec.exhibits.join();
  return (
    <Inspector title={`Record ${rec.position + 1}`} subtitle="Event reconstruction · inferred order" onClose={onClose}>
      <InspectorSection title="Record">
        <Facts
          items={[
            ["Time", <TimeCell key="t" rec={rec} tz={tz} />],
            ["Known by", knownText(rec)],
            ["Status", statusText(rec, dup)],
            ["Reply", replyText(rec, pos)],
          ]}
        />
      </InspectorSection>
      <InspectorSection title="Occurrences">
        <ul className={r.occList} aria-label={`Occurrences of record ${rec.position + 1}`}>
          {rec.occurrences.map((o) => {
            const k = refKey(o.ref);
            return (
              <li key={k} data-occurrence={`${o.ref.file_id}:${o.ref.row_index}`} aria-current={selected === k ? "true" : undefined}>
                <div className={r.occHead}>
                  <span className={x.mono}>{at(o.ref)}</span>
                  <span className={x.muted}>{label(o.account_ref)}</span>
                </div>
                <div className={r.occMeta}>
                  {o.timestamp.utc ? <Timestamp value={o.timestamp.utc} zone={tz} style="seconds" assumed={o.timestamp.status === "assumed"} /> : <span className={x.muted}>No time</span>}
                  <span>
                    Message id <span className={x.mono}>{o.native_message_id ?? "none"}</span>
                  </span>
                </div>
                <div className={r.occActions}>
                  <Button small variant="ghost" icon="timeline" onClick={() => w.go({ merge: messageParam(o.ref) })}>
                    Mark in Timeline
                  </Button>
                  <Button
                    small
                    variant="ghost"
                    icon="external"
                    aria-label={`Open ${at(o.ref)} in Evidence`}
                    onClick={() => w.go({ tab: "evidence", merge: messageParam(o.ref) }, true)}
                  >
                    Open original
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      </InspectorSection>
      <InspectorSection title="What it rests on">
        <ul className={x.list}>
          {rec.checks.length > 0 && (
            <li data-testid="record-checks">Checks across occurrences: {rec.checks.map((c) => `${CHECK[c.name]} ${RESULT[c.result]}`).join(" · ")}.</li>
          )}
          {t.status === "bounded" && <li>Time inferred from the rows next to it in an export whose dated rows are in time order: {t.cited.map(at).join(" and ")}.</li>}
          {rec.reply && (
            <li>
              Reply to message id <span className={x.mono}>{rec.reply.native_target_id}</span>, cited by {rec.reply.cited.map(at).join(", ")}.
              {rec.reply.observation_class !== "observed_fact" && " The link crosses exports: it is inferred from the shared conversation id."}
            </li>
          )}
          <li>
            Distinct sources (dependency graph): {rec.sources.join(", ")}
            {differs ? ` for exhibits ${rec.exhibits.join(", ")}: copies of one export are not independent.` : "."}
          </li>
        </ul>
      </InspectorSection>
      {rec.occurrences.length > 1 && !rec.kind.startsWith("examiner") && (
        <InspectorSection title="Your decision">
          <Decide label="Separate these occurrences" onDecide={(b) => decide("distinct_records", rec.occurrences.map((o) => o.ref), b)} />
        </InspectorSection>
      )}
    </Inspector>
  );
}

type Dup = ReconstructionPayload["possible_duplicates"][number];

function Duplicates({
  p,
  pos,
  decide,
}: {
  p: ReconstructionPayload;
  pos: Map<string, number>;
  decide: (kind: "same_record" | "distinct_records", refs: MessageRef[], basis: DecisionBasis) => void;
}) {
  if (!p.possible_duplicates.length) return null;
  const cols: Column<Dup>[] = [
    { id: "recs", header: "Records", cell: (d) => d.record_ids.map((id) => `#${(pos.get(id) ?? 0) + 1}`).join(", "), width: "76px" },
    {
      id: "occ",
      header: "Occurrences",
      cell: (d) => (
        <span className={r.occ}>
          {d.refs.map((m) => (
            <span key={`${m.file_id}.${m.row_index}`} className={x.nowrap}>
              {at(m)}
            </span>
          ))}
        </span>
      ),
    },
    { id: "st", header: "Status", cell: (d) => (d.status === "unresolved" ? "Unresolved" : "Marked different"), width: "110px" },
    {
      id: "decide",
      header: "Your decision",
      cell: (d) =>
        d.status === "unresolved" ? (
          <span className={r.decisions}>
            <Decide label="Same message" onDecide={(b) => decide("same_record", d.refs, b)} />
            <Decide label="Different messages" onDecide={(b) => decide("distinct_records", d.refs, b)} />
          </span>
        ) : (
          "–"
        ),
      width: "300px",
    },
  ];
  return (
    <Panel
      title="Possible duplicates"
      titleId="recon-dup-h"
      meta={`${p.possible_duplicates.length}`}
      flush
      help={
        <HelpTip title="Possible duplicates">
          Unresolved: the same content and account label without a shared message id. Never joined unless you decide; each decision names its basis, is recorded in the
          case history and can be withdrawn.
        </HelpTip>
      }
    >
      <div className={`${r.wrap} ${r.tall}`}>
        <DataTable
          caption="Possible duplicates"
          hideCaption
          columns={cols}
          rows={p.possible_duplicates}
          rowKey={(d) => d.group_id}
          rowAttrs={() => ({ "data-testid": "duplicate-row" })}
        />
      </div>
    </Panel>
  );
}

type OrderRow = ReconstructionPayload["order_conflicts"][number];

function OrderConflicts({ p, pos }: { p: ReconstructionPayload; pos: Map<string, number> }) {
  if (!p.order_conflicts.length) return null;
  const cols: Column<OrderRow>[] = [
    { id: "recs", header: "Records", cell: (o) => `#${(pos.get(o.record_a) ?? 0) + 1} and #${(pos.get(o.record_b) ?? 0) + 1}` },
    { id: "a", header: "First in", cell: (o) => <span className={x.mono}>{o.a_first_in}</span> },
    { id: "b", header: "Reversed in", cell: (o) => <span className={x.mono}>{o.b_first_in}</span> },
  ];
  return (
    <Panel title="Rows in a different order in two exports" titleId="recon-order-h" meta={`${p.order_conflicts.length}`} flush>
      <div className={r.wrap}>
        <DataTable
          caption="Rows in a different order in two exports"
          hideCaption
          columns={cols}
          rows={p.order_conflicts}
          rowKey={(o) => `${o.record_a}:${o.record_b}:${o.b_first_in}`}
        />
      </div>
    </Panel>
  );
}

type DecisionRow = ReconstructionPayload["decisions"][number];

function Decisions({ p, onWithdraw }: { p: ReconstructionPayload; onWithdraw: (id: string) => void }) {
  if (!p.decisions.length) return null;
  const cols: Column<DecisionRow>[] = [
    { id: "kind", header: "Decision", cell: (d) => (d.kind === "same_record" ? "Same message" : "Different messages"), width: "150px" },
    { id: "occ", header: "Occurrences", cell: (d) => d.refs.map(at).join(", ") },
    { id: "basis", header: "Basis", cell: (d) => BASES.find(([k]) => k === d.basis)?.[1] ?? d.basis, width: "160px" },
    { id: "state", header: "State", cell: (d) => (d.state === "active" ? "Applied" : STALE[d.stale_reason ?? ""]), width: "200px" },
    {
      id: "act",
      header: "Action",
      cell: (d) => (
        <Button small variant="ghost" onClick={() => onWithdraw(d.decision_id)}>
          Withdraw
        </Button>
      ),
      width: "110px",
    },
  ];
  return (
    <Panel
      title="Your decisions"
      titleId="recon-decisions-h"
      meta={`${p.decisions.length}`}
      flush
      help={<HelpTip title="Your decisions">Examiner assertions, not findings: each is recorded with its basis in the case history and can be withdrawn.</HelpTip>}
    >
      <div className={r.wrap}>
        <DataTable caption="Your reconstruction decisions" hideCaption columns={cols} rows={p.decisions} rowKey={(d) => d.decision_id} />
      </div>
    </Panel>
  );
}
