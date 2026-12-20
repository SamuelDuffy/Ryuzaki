"use client";

// Phase 08: conversation reconstruction, inside the Timeline tab (no new tab). Overlapping exports
// of one conversation are reconciled into a partial chronology: what each export observed stays
// separate from what is inferred. A record that joins exports lists every check it rests on; a
// shared id whose content or time differs is a conflict, never combined; equal content without a
// shared id is a possible duplicate the examiner decides; undated records are bounded only by the
// rows of exports in time order, each bound cited; a missing reply target stays missing. The
// Timeline above keeps counting the original observations; this sequence is never added to it.
// Metadata only: occurrences open their text through the audited Evidence view.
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
import { excludesMessages, fmtDateTime, zoneName } from "@/lib/caseScope";
import { messageParam, refKey } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import m from "./modules.module.css";
import { LoadNote, ModuleHead } from "./ModuleParts";
import { BASES, CountsTable, Decisions, ExhibitsTable, OrderConflicts, at } from "./ReconstructionTables";
import { shown, useLoad, useWorkspace } from "./workspace";

type Filter = "all" | "conflicts" | "missing" | "duplicates" | "undated" | "joined";
const FILTERS: [Filter, string][] = [
  ["all", "All records"],
  ["conflicts", "Conflicts"],
  ["missing", "Missing reply targets"],
  ["duplicates", "Possible duplicates"],
  ["undated", "Undated"],
  ["joined", "Joined across exports"],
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
const RESULT: Record<string, string> = {
  agree: "agrees",
  differ: "differs",
  not_comparable: "not comparable",
};
const WITHHELD: Record<string, string> = {
  no_chronological_source: "Not inferred: no export holding it has its dated rows in time order",
  no_dated_neighbour: "Not inferred: no dated row near it",
  bounds_disagree: "Not inferred: the exports' bounds disagree",
  source_unavailable: "Not inferred: an export can't be read",
};

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function timeText(r: ReconstructedRecord, tz: string): string {
  const t = r.time;
  const f = (x: string | null | undefined) => (x ? fmtDateTime(x, tz) : "–");
  if (t.status === "explicit" || t.status === "assumed") return f(t.earliest);
  if (t.status === "conflicting") return `${f(t.earliest)} – ${f(t.latest)}`;
  if (t.status !== "bounded") return "–";
  if (t.earliest && t.latest) return `between ${f(t.earliest)} and ${f(t.latest)}`;
  return t.earliest ? `after ${f(t.earliest)}` : `before ${f(t.latest)}`;
}

function knownText(r: ReconstructedRecord): string {
  const t = r.time;
  if (t.status === "explicit") return "Stated with an offset";
  if (t.status === "assumed") return "Assumed: no zone in the export";
  if (t.status === "conflicting") return "Exports disagree";
  if (t.status === "bounded") return "Inferred from row order";
  return WITHHELD[t.withheld ?? ""] ?? "Unknown";
}

function Decide({ label, onDecide }: { label: string; onDecide: (b: DecisionBasis) => void }) {
  const [basis, setBasis] = useState<DecisionBasis>("examiner_knowledge");
  return (
    <span className={m.inline}>
      <select aria-label={`Basis: ${label}`} value={basis} onChange={(e) => setBasis(e.target.value as DecisionBasis)}>
        {BASES.map(([k, t]) => (
          <option key={k} value={k}>
            {t}
          </option>
        ))}
      </select>
      <button type="button" className={m.link} onClick={() => onDecide(basis)}>
        {label}
      </button>
    </span>
  );
}

type Ctx = {
  p: ReconstructionPayload;
  tz: string;
  label: (accountRef: string) => string;
  pos: Map<string, number>;
  selected: string | undefined;
  decide: (kind: "same_record" | "distinct_records", refs: MessageRef[], basis: DecisionBasis) => void;
};

function Details({ r, ctx }: { r: ReconstructedRecord; ctx: Ctx }) {
  const { go } = useWorkspace();
  const t = r.time;
  const differs = r.sources.join() !== r.exhibits.join();
  return (
    <div className={m.records}>
      <table className={m.table} aria-label={`Occurrences of record ${r.position + 1}`}>
        <thead>
          <tr>
            <th scope="col">Exhibit · row</th>
            <th scope="col">Account</th>
            <th scope="col">Time ({zoneName(ctx.tz)})</th>
            <th scope="col">Message id</th>
            <th scope="col">
              <span className={m.srOnly}>Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {r.occurrences.map((o) => (
            <tr
              key={refKey(o.ref)}
              data-occurrence={`${o.ref.file_id}:${o.ref.row_index}`}
              className={ctx.selected === refKey(o.ref) ? m.rowSel : undefined}
            >
              <td>
                <span className={v.ex}>{o.ref.file_id}</span> <span className={m.small}>{o.ref.row_index}</span>
              </td>
              <td className={m.cWho}>{ctx.label(o.account_ref)}</td>
              <td className={m.cTime}>
                {o.timestamp.utc ? fmtDateTime(o.timestamp.utc, ctx.tz) : "no time"}
                {o.timestamp.status === "assumed" && <span className={m.small}> (assumed)</span>}
              </td>
              <td className={m.mono}>{o.native_message_id ?? "none"}</td>
              <td className={m.right}>
                <span className={m.inline}>
                  <button type="button" className={m.link} onClick={() => go({ merge: messageParam(o.ref) })}>
                    Mark in Timeline
                  </button>
                  <button
                    type="button"
                    className={m.link}
                    aria-label={`Open ${at(o.ref)} in Evidence`}
                    onClick={() => go({ tab: "evidence", merge: messageParam(o.ref) }, true)}
                  >
                    Open
                  </button>
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className={m.rules}>
        {r.checks.length > 0 && (
          <li data-testid="record-checks">
            Checks across occurrences: {r.checks.map((c) => `${CHECK[c.name]} ${RESULT[c.result]}`).join(" · ")}.
          </li>
        )}
        {t.status === "bounded" && (
          <li>Time inferred from the rows next to it in an export whose dated rows are in time order: {t.cited.map(at).join(" and ")}.</li>
        )}
        {r.reply && (
          <li>
            Reply to message id <span className={m.mono}>{r.reply.native_target_id}</span>, cited by {r.reply.cited.map(at).join(", ")}.
            {r.reply.observation_class !== "observed_fact" && " The link crosses exports: it is inferred from the shared conversation id."}
          </li>
        )}
        <li>
          Distinct sources (dependency graph): {r.sources.join(", ")}
          {differs ? ` for exhibits ${r.exhibits.join(", ")}: copies of one export are not independent.` : "."}
        </li>
      </ul>
      {r.occurrences.length > 1 && !r.kind.startsWith("examiner") && (
        <Decide
          label="Separate these occurrences"
          onDecide={(b) =>
            ctx.decide(
              "distinct_records",
              r.occurrences.map((o) => o.ref),
              b,
            )
          }
        />
      )}
    </div>
  );
}

function replyText(r: ReconstructedRecord, pos: Map<string, number>): string {
  const x = r.reply;
  if (!x) return "–";
  if (x.status === "target_missing") return "Target missing from every export";
  if (x.status === "ambiguous") return "Ambiguous target";
  const n = pos.get(x.target_record_id ?? "");
  const parts = [`To #${(n ?? 0) + 1}`, x.status === "resolved_across_exhibits" ? "in another export (inferred)" : "same export"];
  if (x.target_conflicting) parts.push("target in conflict");
  if (x.after_target === false) parts.push("dated before its target");
  return parts.join(", ");
}

function statusText(r: ReconstructedRecord, dup: boolean): string {
  let s = STATUS[r.kind];
  if (r.kind === "conflict") {
    const d = r.checks.filter((c) => c.result === "differ").map((c) => CHECK[c.name]);
    s += `: ${d.join(", ")} differ${d.length === 1 ? "s" : ""}`;
  }
  return dup ? `${s}; possible duplicate` : s;
}

function Records({ rows, ctx, dupRecords }: { rows: ReconstructedRecord[]; ctx: Ctx; dupRecords: Set<string> }) {
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toggle = (id: string) =>
    setOpen((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  if (!rows.length) return <p className={m.muted}>No records in this view.</p>;
  return (
    <div className={m.tableWrap}>
      <table className={`${m.table} ${m.wrapHead}`} aria-label="Reconstructed sequence">
        <thead>
          <tr>
            <th scope="col" className={m.num}>
              #
            </th>
            <th scope="col">Time ({zoneName(ctx.tz)})</th>
            <th scope="col">How the time is known</th>
            <th scope="col">Exhibit · row</th>
            <th scope="col">Status</th>
            <th scope="col">Reply</th>
            <th scope="col">
              <span className={m.srOnly}>Details</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.flatMap((r) => {
            const isOpen = open.has(r.record_id);
            const sel = r.occurrences.some((o) => refKey(o.ref) === ctx.selected);
            const row = (
              <tr key={r.record_id} data-testid="reconstruction-row" data-kind={r.kind} className={sel ? m.rowSel : undefined}>
                <td className={m.num}>{r.position + 1}</td>
                <td className={m.cTime}>{timeText(r, ctx.tz)}</td>
                <td>{knownText(r)}</td>
                <td>
                  {r.occurrences.map((o) => (
                    <span key={refKey(o.ref)} className={m.nowrap}>
                      <span className={v.ex}>{o.ref.file_id}</span> <span className={m.small}>{o.ref.row_index}</span>{" "}
                    </span>
                  ))}
                </td>
                <td>{statusText(r, dupRecords.has(r.record_id))}</td>
                <td>{replyText(r, ctx.pos)}</td>
                <td className={m.right}>
                  <button
                    type="button"
                    className={m.link}
                    aria-expanded={isOpen}
                    aria-label={`Details of record ${r.position + 1}`}
                    onClick={() => toggle(r.record_id)}
                  >
                    {isOpen ? "Hide" : "Details"}
                  </button>
                </td>
              </tr>
            );
            return isOpen
              ? [
                  row,
                  <tr key={`${r.record_id}:d`} className={m.subRow}>
                    <td colSpan={7}>
                      <Details r={r} ctx={ctx} />
                    </td>
                  </tr>,
                ]
              : [row];
          })}
        </tbody>
      </table>
    </div>
  );
}

function Duplicates({ ctx }: { ctx: Ctx }) {
  const { p } = ctx;
  if (!p.possible_duplicates.length) return null;
  return (
    <table className={m.table} aria-label="Possible duplicates">
      <thead>
        <tr>
          <th scope="col">Records</th>
          <th scope="col">Occurrences</th>
          <th scope="col">Status</th>
          <th scope="col">
            <span className={m.srOnly}>Decide</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {p.possible_duplicates.map((d) => (
          <tr key={d.group_id} data-testid="duplicate-row">
            <td>{d.record_ids.map((id) => `#${(ctx.pos.get(id) ?? 0) + 1}`).join(", ")}</td>
            <td>{d.refs.map(at).join(", ")}</td>
            <td>
              {d.status === "unresolved"
                ? "Unresolved: same content and account label, no shared id"
                : "You marked them as different messages"}
            </td>
            <td className={m.right}>
              {d.status === "unresolved" && (
                <span className={m.inline}>
                  <Decide label="Same message" onDecide={(b) => ctx.decide("same_record", d.refs, b)} />
                  <Decide label="Different messages" onDecide={(b) => ctx.decide("distinct_records", d.refs, b)} />
                </span>
              )}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function ReconstructionPanel() {
  const w = useWorkspace();
  const { caseData, loc, pin } = w;
  const caseId = caseData.case_id;
  const fileIds = loc.scope.fileIds;
  const tz = loc.scope.tz;
  const [n, setN] = useState(0);
  const [filter, setFilter] = useState<Filter>("all");
  const [note, setNote] = useState("");
  // Messages only: nothing to read when the case has none or the type filter leaves them out.
  const active = caseData.files.length > 0 && !excludesMessages(loc.scope);
  const key = active ? JSON.stringify([fileIds, n]) : null;
  const [state, retry] = useLoad<CaseReconstruction>(
    key,
    () =>
      reconstructionApi.get(caseId, {
        fileIds,
        snapshotId: pin.current ?? undefined,
      }),
    "The reconstruction could not be read.",
  );
  const data = shown(state);
  const res = data?.result;
  const p = res?.payload ?? null;
  const labels = useMemo(() => new Map((w.accounts?.list ?? []).map((a) => [a.ref, a.label])), [w.accounts]);
  const pos = useMemo(() => new Map((p?.records ?? []).map((r) => [r.record_id, r.position])), [p]);
  const dupRecords = useMemo(
    () => new Set((p?.possible_duplicates ?? []).filter((d) => d.status === "unresolved").flatMap((d) => d.record_ids)),
    [p],
  );

  const decide = async (kind: "same_record" | "distinct_records", refs: MessageRef[], basis: DecisionBasis) => {
    try {
      await reconstructionApi.decide(caseId, { kind, refs, basis });
      setNote("Decision recorded in the case history.");
      setN((x) => x + 1);
    } catch (e) {
      setNote(errorText(e, "The decision could not be recorded."));
    }
  };
  const withdraw = async (id: string) => {
    try {
      await reconstructionApi.withdraw(caseId, id);
      setNote("Decision withdrawn. Recorded in the case history.");
      setN((x) => x + 1);
    } catch (e) {
      setNote(errorText(e, "The decision could not be withdrawn."));
    }
  };
  const exportIt = async () => {
    if (!data || !res) return;
    try {
      const blob = await api.exportCase(caseId, {
        snapshot_id: data.snapshot.snapshot_id,
        items: [
          {
            kind: "reconstruction",
            file_ids: fileIds,
            result_id: res.result_id,
          },
        ],
      });
      const sha = (JSON.parse(await blob.text()) as { document_sha256: string }).document_sha256;
      save(`ryuzaki-export-${caseId.slice(0, 8)}-${sha.slice(0, 12)}.json`, blob);
      setNote(`Exported the reconstruction refs and chronology constraints (document ${sha.slice(0, 12)}). Recorded in the case history.`);
    } catch (e) {
      setNote(errorText(e, "The export could not be made."));
    }
  };

  const rows = (p?.records ?? []).filter((r) => {
    if (filter === "conflicts") return r.kind === "conflict" || r.time.status === "conflicting";
    if (filter === "missing") return r.reply?.status === "target_missing" || r.reply?.status === "ambiguous";
    if (filter === "duplicates") return dupRecords.has(r.record_id);
    if (filter === "undated") return r.time.status === "unknown" || r.time.status === "bounded";
    if (filter === "joined") return r.exhibits.length > 1;
    return true;
  });
  const ctx: Ctx | null = p
    ? {
        p,
        tz,
        label: (ref) => labels.get(ref) ?? "–",
        pos,
        selected: loc.params.m,
        decide: (k, refs, b) => void decide(k, refs, b),
      }
    : null;
  const inconclusive = res?.status === "insufficient";
  if (!active) return null;

  return (
    <section className={m.card} aria-labelledby="recon-h" data-testid="reconstruction">
      <ModuleHead id="recon-h" title="Conversation reconstruction" meta={<span className={m.experimental}>Experimental</span>}>
        {p && (
          <button type="button" className={m.link} onClick={() => void exportIt()}>
            Export refs and constraints
          </button>
        )}
      </ModuleHead>
      <p className={m.expNote}>
        Overlapping exports of one conversation as one partial sequence. The counts above are the original observations; this sequence is
        kept separate and never added to them.
      </p>
      <LoadNote state={state} what="reconstruction" onRetry={retry} />
      <p className={m.live} role="status" aria-live="polite">
        {note}
      </p>
      {res && !p && res.reasons.includes("too_many_records") && (
        <p className={m.warnNote}>Too many messages to reconcile at once: choose fewer exhibits in the scope.</p>
      )}
      {inconclusive && (
        <div className={m.outcome} data-testid="reconstruction-inconclusive">
          <b>Inconclusive</b>
          <span>
            {res.reasons.includes("no_message_exhibits")
              ? "No message exhibit is in scope."
              : "No two exports in scope share a conversation id read from the export, so nothing was joined. Each record below is one export's own observation."}
          </span>
        </div>
      )}
      {res?.status === "partial" && (
        <p className={m.warnNote}>Some exhibits can&rsquo;t be read; their messages are not in this sequence.</p>
      )}
      {p && ctx && (
        <>
          <CountsTable p={p} />
          <ExhibitsTable p={p} />
          <div className={m.head}>
            <label className={m.inline}>
              <span>Show</span>
              <select value={filter} onChange={(e) => setFilter(e.target.value as Filter)} aria-label="Show records">
                {FILTERS.map(([k, t]) => (
                  <option key={k} value={k}>
                    {t}
                  </option>
                ))}
              </select>
            </label>
            <span className={m.small} data-testid="reconstruction-shown">
              {plural(rows.length, "record")} of {p.records.length}
            </span>
          </div>
          <Records rows={rows} ctx={ctx} dupRecords={dupRecords} />
          <Duplicates ctx={ctx} />
          <OrderConflicts p={p} pos={pos} />
          <Decisions p={p} onWithdraw={(id) => void withdraw(id)} />
          <details className={m.fold}>
            <summary>How records are reconciled</summary>
            <ul className={m.rules}>
              <li>
                Exports are joined only by the same message id in the same conversation, with the conversation id read from the export
                (Discord exports for now).
              </li>
              <li>
                A joined record lists every check. A shared id whose content, time, account or reply target differs is a conflict and is not
                combined.
              </li>
              <li>
                Same content without a shared id is a possible duplicate. It is never joined unless you decide so; your decisions are
                recorded and can be withdrawn.
              </li>
              <li>
                An undated record is bounded by the dated rows next to it only in an export whose dated rows are in time order. That assumes
                the export kept its undated rows in place too; a moved undated row can make the bound wrong.
              </li>
              <li>Missing messages are never created: a reply whose target is in no export stays unresolved.</li>
              <li>Distinct sources follow the dependency graph (Overview): copies of one export are not independent.</li>
            </ul>
          </details>
        </>
      )}
    </section>
  );
}
