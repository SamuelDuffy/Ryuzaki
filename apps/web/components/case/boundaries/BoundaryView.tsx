"use client";

// Analysis > Author boundaries (Phase 06): EXPERIMENTAL, examiner-only. One account's messages
// in verified order (time, then source ordinal). The examiner marks a possible author boundary
// between two adjacent messages with a reason; segments follow from those marks only, with
// their coverage and an explicit "Insufficient text" below the floor. Style groups ("segment 3
// resembles segment 1") are a separate examiner record and never move a boundary. A message row
// opens in the shared inspector (audited original); a segment, mark or group opens here. There
// is no model, prediction or multi-author conclusion anywhere in this view.
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { ApiError } from "@/lib/api/client";
import {
  boundariesApi,
  type BoundaryBasis,
  type BoundaryMarkIn,
  type BoundaryReviewResponse,
  type GroupView,
  type MarkView,
  type SequenceSegment,
  type SequenceUnit,
  type StyleGroupIn,
} from "@/lib/api/boundaries";
import type { MessageRef } from "@/lib/api/types";
import { messageParam, refKey } from "@/lib/evidenceView";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  Button,
  DataTable,
  EvidenceRef,
  ExperimentalNotice,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  type Column,
} from "@/components/ui";
import { analysisModule, Counts, LoadState, PartialSources, RunFacts, kit as k, type RunStatus } from "../analysis/kit";
import s from "./boundaries.module.css";

const BASIS: [BoundaryBasis, string][] = [
  ["punctuation", "Punctuation"],
  ["casing", "Casing"],
  ["vocabulary", "Vocabulary"],
  ["spelling", "Spelling"],
  ["formatting", "Formatting"],
  ["length", "Message length"],
  ["register", "Register"],
  ["other", "Other"],
];
const BASIS_TEXT = Object.fromEntries(BASIS) as Record<string, string>;
const EXCLUSION: Record<string, string> = {
  undated: "no usable time",
  assumed_time: "assumed time (policy)",
  system: "system notice",
  bot: "bot",
  quote: "quote only",
  forward: "forwarded",
  empty: "empty",
  media: "media placeholder",
};
const STATE: Record<string, { title: string; body: string }> = {
  insufficient_text: {
    title: "Insufficient text for two segments.",
    body: "Below the coverage floor this sequence cannot hold two segments that meet it. Marks can still be recorded; every segment below the floor reads Insufficient text and stays ungrouped.",
  },
  missing_order: { title: "No usable order.", body: "None of this account’s messages has a time to order them by. Include assumed times in the scope if the export is zoneless." },
  input_cap: { title: "Too many messages to review here.", body: "The sequence is above the review cap; narrow the case to fewer messages of this account." },
  empty: { title: "No messages of this account to review.", body: "Every message was excluded or the account has none." },
};
const LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("");

function markStatus(m: MarkView): string {
  if (m.status !== "ok") return "Stale: no longer adjacent";
  return m.tied_time ? "Current · same time on both sides" : "Current";
}

const toIn =(m: MarkView["mark"]): BoundaryMarkIn => ({ mark_id: m.mark_id, before: m.before, after: m.after, basis: m.basis, reason: m.reason });
const groupIn = (g: GroupView["group"]): StyleGroupIn => ({ group_id: g.group_id, label: g.label, members: g.members, reason: g.reason });

export default function BoundaryView() {
  const def = analysisModule("boundaries");
  const w = useWorkspace();
  const { caseData, loc, go, accounts } = w;
  const tz = loc.scope.tz;
  const pr = loc.params;
  const account = pr.ba ?? (loc.scope.accountRefs.length === 1 ? (loc.scope.accountRefs[0] as string) : "");
  const [pick, setPick] = useState(account);
  useEffect(() => setPick(account), [account]);

  const key = pr.ba ? JSON.stringify([caseData.case_id, pr.ba, loc.scope.assumed, w.epoch]) : null;
  const [state, retry] = useLoad<BoundaryReviewResponse>(
    key,
    () => boundariesApi.get(caseData.case_id, { accountRef: pr.ba ?? "", includeAssumed: loc.scope.assumed, snapshotId: w.pin.current ?? undefined }),
    "The boundary review could not be read.",
  );
  // A save answers with the whole review; it replaces the loaded one until the next load.
  const [saved, setSaved] = useState<BoundaryReviewResponse | null>(null);
  useEffect(() => setSaved(null), [key]);
  const data = saved ?? shown(state);
  const seq = data?.sequence;
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const selectedUnit = useMemo(() => (seq && pr.m ? (seq.units.find((u) => refKey(u.ref) === pr.m) ?? null) : null), [seq, pr.m]);
  const markAt = useMemo(() => new Map((seq?.marks ?? []).filter((m) => m.status === "ok").map((m) => [m.position as number, m])), [seq]);
  const segOf = useMemo(() => {
    const out = new Map<number, SequenceSegment>();
    for (const g of seq?.segments ?? []) for (let p = g.first_position; p <= g.last_position; p++) out.set(p, g);
    return out;
  }, [seq]);

  const save = async (what: "marks" | "groups", marks?: BoundaryMarkIn[], groups?: StyleGroupIn[]) => {
    if (!data || !pr.ba) return false;
    setBusy(true);
    setProblem("");
    const base = {
      accountRef: pr.ba,
      includeAssumed: loc.scope.assumed,
      snapshotId: w.pin.current ?? undefined,
      baseRevision: what === "marks" ? data.marks_revision : data.groups_revision,
    };
    try {
      const r = what === "marks" ? await boundariesApi.saveMarks(caseData.case_id, base, marks ?? []) : await boundariesApi.saveGroups(caseData.case_id, base, groups ?? []);
      setSaved(r);
      return true;
    } catch (e) {
      setProblem(e instanceof ApiError ? e.message : "The review could not be saved.");
      return false;
    } finally {
      setBusy(false);
    }
  };
  const marksIn = () => (seq?.marks ?? []).map((m) => toIn(m.mark));
  const groupsIn = () => (seq?.groups ?? []).map((g) => groupIn(g.group));

  const open = (r: MessageRef) => go({ merge: { ...messageParam(r), bi: undefined } });
  const choose = (x: FormEvent) => {
    x.preventDefault();
    if (pick) go({ merge: { ba: pick, bi: undefined, m: undefined } });
  };

  if (!caseData.files.length)
    return (
      <div className={k.view} data-testid="boundaries">
        <AvailabilityState kind="empty" title="No exhibits yet. Add one to review an account." data-state="empty" />
      </div>
    );

  let status: RunStatus = { text: "Not chosen", tone: "muted", note: "Choose one account, then Review." };
  if (state.kind === "loading" && !data) status = { text: "Reading…", tone: "muted" };
  else if (state.kind === "error" || state.kind === "unavailable") status = { text: "Failed", tone: "danger" };
  else if (state.kind === "stale") status = { text: "Exhibits changed: read again", tone: "warn" };
  else if (seq) status = { text: seq.state === "ready" ? "Ready for review" : (STATE[seq.state]?.title ?? seq.state), tone: seq.state === "ready" ? undefined : "warn", note: "Examiner observations only" };
  const who = pr.ba ? accounts?.list.find((a) => a.ref === pr.ba) : null;

  const sel = pr.bi ?? "";
  const selSeg = sel.startsWith("s") && seq ? (seq.segments.find((g) => g.index === Number(sel.slice(1))) ?? null) : null;
  const selMark = sel.startsWith("b") && seq ? (seq.marks.find((m) => m.mark.mark_id === sel.slice(1)) ?? null) : null;
  const selGroup = sel.startsWith("g") && seq ? (seq.groups.find((g) => g.group.group_id === sel.slice(1)) ?? null) : null;
  const pickItem = (v: string | null) => go({ merge: { bi: v ?? undefined, m: undefined } });

  const unitCols: Column<SequenceUnit>[] = [
    { id: "p", header: "Position", cell: (u) => u.position, sortValue: (u) => u.position, align: "end", width: "88px" },
    { id: "t", header: "Time", cell: (u) => <Timestamp value={u.utc} zone={tz} assumed={u.assumed_time} />, nowrap: true },
    { id: "ref", header: "Message", cell: (u) => `${u.ref.file_id} row ${u.ref.row_index}`, mono: true },
    { id: "n", header: "Tokens", cell: (u) => u.n_tokens, align: "end", width: "88px" },
    { id: "seg", header: "Segment", cell: (u) => segOf.get(u.position)?.index ?? "–", align: "end", width: "88px" },
    {
      id: "b",
      header: "Before this message",
      cell: (u) => {
        const m = markAt.get(u.position);
        const notes = [m ? `Boundary marked: ${BASIS_TEXT[m.mark.basis]}` : "", u.long_gap_before ? "Long gap (coverage break)" : "", u.tied_time_before ? "Same time as previous" : ""].filter(Boolean);
        return notes.length ? notes.join(" · ") : <span className={k.muted}>–</span>;
      },
    },
  ];
  const segCols: Column<SequenceSegment>[] = [
    { id: "i", header: "Segment", cell: (g) => g.index, align: "end", width: "88px" },
    { id: "r", header: "Positions", cell: (g) => `${g.first_position}–${g.last_position}` },
    { id: "u", header: "Messages", cell: (g) => g.n_units, align: "end", width: "96px" },
    { id: "n", header: "Tokens", cell: (g) => g.n_tokens, align: "end", width: "96px" },
    { id: "s", header: "Coverage", cell: (g) => (g.status === "sufficient" ? "Meets the floor" : "Insufficient text") },
    {
      id: "d",
      header: "Dates",
      cell: (g) => (
        <>
          <Timestamp value={g.start_utc} zone={tz} style="short" /> to <Timestamp value={g.end_utc} zone={tz} style="short" />
          {g.contains_long_gap && <span className={k.cellSub}>contains a long gap</span>}
        </>
      ),
    },
  ];
  const markCols: Column<MarkView>[] = [
    { id: "p", header: "Before position", cell: (m) => (m.status === "ok" ? m.position : "–"), align: "end", width: "120px" },
    { id: "b", header: "Basis", cell: (m) => BASIS_TEXT[m.mark.basis] ?? m.mark.basis },
    { id: "s", header: "Status", cell: markStatus },
    { id: "r", header: "Reason", cell: (m) => <span className={s.reason}>{m.mark.reason}</span> },
  ];
  const groupCols: Column<GroupView>[] = [
    { id: "l", header: "Group", cell: (g) => g.group.label, width: "96px" },
    {
      id: "m",
      header: "Segments",
      cell: (g) => g.members.map((m) => (m.status === "ok" ? `segment ${m.segment}` : "a segment no longer marked")).join(", "),
    },
    { id: "r", header: "Reason", cell: (g) => <span className={s.reason}>{g.group.reason}</span> },
  ];

  return (
    <div className={k.view} data-testid="boundaries">
      <Panel
        title="Setup"
        titleId="bd-setup-h"
        help={
          <HelpTip title="Author boundaries">
            Lists one account’s messages in order so you can mark where you see a possible change of writer, with your reason. Segments follow
            from your marks only. Grouping similar segments is a separate record you make. Nothing here is predicted or scored, and no mark is a
            conclusion that more than one person wrote.
          </HelpTip>
        }
      >
        <div className={k.setup}>
          <form className={s.form} onSubmit={choose} aria-label="Sequence selection">
            <label className={s.field}>
              <span>Account</span>
              <select aria-label="Account" value={pick} onChange={(x) => setPick(x.target.value)}>
                <option value="">Choose</option>
                {(accounts?.list ?? []).map((a) => (
                  <option key={a.ref} value={a.ref}>
                    {a.label} ({a.fileId})
                  </option>
                ))}
              </select>
            </label>
            <Button type="submit" variant="primary" disabled={!pick}>
              Review
            </Button>
          </form>
          <RunFacts
            def={def}
            scope={
              <>
                One account of one exhibit, in message order
                <small>{loc.scope.assumed ? "Assumed times included" : "Explicit times only"}; other filters not applied</small>
              </>
            }
            inputs={who ? `${who.label} (${who.fileId})` : <span className={k.muted}>Not chosen</span>}
            run={status}
          />
        </div>
      </Panel>

      <ExperimentalNotice gate={def.status.gate ?? ""} data-testid="experimental-note">
        Your observations only: no model proposes a boundary, and a mark or group is never a finding that the messages had more than one writer.
      </ExperimentalNotice>

      {!pr.ba && <p className={k.sub}>Choose one account, then Review, to list its messages in order.</p>}
      <LoadState state={state} what="boundary review" onRetry={retry} />
      {problem && (
        <p className={k.problem} role="alert">
          {problem}
        </p>
      )}

      {data && seq && (
        <>
          <Panel title="Sequence" titleId="bd-seq-h" meta={`${seq.units.length} messages`} flush>
            <div className={k.body}>
              <PartialSources sources={data.sources} />
              {seq.state !== "ready" && (
                <AvailabilityState kind="insufficient" inline title={STATE[seq.state]?.title ?? seq.state} data-state={seq.state} data-testid="sequence-state">
                  {STATE[seq.state]?.body}
                </AvailabilityState>
              )}
              <Counts
                label="Coverage"
                items={[
                  ["Account messages", seq.counts.n_account_messages],
                  ["In the sequence", seq.counts.n_units],
                  ["Tokens", seq.counts.n_tokens],
                  ["Segments", seq.segments.length],
                  ["Floor per segment", `${seq.min_segment_units} messages, ${seq.min_segment_tokens} tokens`],
                ]}
              />
              <p className={k.line}>
                <span>
                  Excluded:{" "}
                  {seq.counts.excluded.length ? seq.counts.excluded.map(([c, n]) => `${n} ${EXCLUSION[c as string] ?? c}`).join(", ") : "none"}
                </span>
                <span>Tokens: {seq.tokenizer}</span>
              </p>
              {selectedUnit && (
                <MarkForm
                  unit={selectedUnit}
                  prev={seq.units[selectedUnit.position - 2] ?? null}
                  existing={markAt.get(selectedUnit.position) ?? null}
                  busy={busy}
                  onAdd={(m) => save("marks", [...marksIn(), m])}
                />
              )}
              {!selectedUnit && seq.units.length > 1 && <p className={k.sub}>Select a message to mark a possible boundary before it.</p>}
            </div>
            <DataTable
              caption="Messages of the account in order"
              hideCaption
              columns={unitCols}
              rows={[...seq.units]}
              rowKey={(u) => refKey(u.ref)}
              activeKey={selectedUnit ? refKey(selectedUnit.ref) : null}
              onActiveChange={(_, u) => (u ? open(u.ref) : go({ merge: { m: undefined } }))}
              rowAttrs={(u) => ({ "data-position": String(u.position), "data-boundary": markAt.has(u.position) ? "1" : undefined })}
              maxHeight="420px"
            />
          </Panel>

          <Panel title="Segments" titleId="bd-seg-h" meta={`${seq.segments.length}`} help={<HelpTip title="Segments">Cut by your current marks only. Grouping never changes them.</HelpTip>} flush>
            <DataTable
              caption="Segments cut by your marks"
              hideCaption
              columns={segCols}
              rows={[...seq.segments]}
              rowKey={(g) => `s${g.index}`}
              activeKey={selSeg ? `s${selSeg.index}` : null}
              onActiveChange={(v) => pickItem(v)}
              rowAttrs={(g) => ({ "data-status": g.status })}
            />
          </Panel>

          <Panel title="Boundary marks" titleId="bd-marks-h" meta={`${seq.marks.length} · revision ${data.marks_revision}`} flush>
            <DataTable
              caption="Your boundary marks"
              hideCaption
              columns={markCols}
              rows={[...seq.marks]}
              rowKey={(m) => `b${m.mark.mark_id}`}
              activeKey={selMark ? `b${selMark.mark.mark_id}` : null}
              onActiveChange={(v) => pickItem(v)}
              empty="No boundary marked."
            />
          </Panel>

          <Panel
            title="Style groups"
            titleId="bd-groups-h"
            meta={`${seq.groups.length} · revision ${data.groups_revision}`}
            help={<HelpTip title="Style groups">Your record that segments resemble each other, kept apart from the marks. A group cannot establish how many people wrote, or who.</HelpTip>}
            flush
          >
            <div className={k.body}>
              <GroupForm segments={seq.segments} groups={seq.groups} busy={busy} onAdd={(g) => save("groups", undefined, [...groupsIn(), g])} />
            </div>
            <DataTable
              caption="Your style groups"
              hideCaption
              columns={groupCols}
              rows={[...seq.groups]}
              rowKey={(g) => `g${g.group.group_id}`}
              activeKey={selGroup ? `g${selGroup.group.group_id}` : null}
              onActiveChange={(v) => pickItem(v)}
              empty="No group recorded. Segments stay ungrouped."
            />
          </Panel>
        </>
      )}

      {selSeg && (
        <Inspector title={`Segment ${selSeg.index}`} subtitle="Author boundaries · experimental" onClose={() => pickItem(null)}>
          <div className={k.insp} data-testid="segment-detail">
            <InspectorSection title="Coverage">
              <Facts
                items={[
                  ["Positions", `${selSeg.first_position}–${selSeg.last_position}`],
                  ["Messages", selSeg.n_units],
                  ["Tokens", selSeg.n_tokens],
                  ["Coverage", selSeg.status === "sufficient" ? "Meets the floor" : "Insufficient text"],
                ]}
              />
            </InspectorSection>
            <InspectorSection title="Source messages">
              <EvidenceRef value={refKey(selSeg.first_ref)} label="first" onOpen={() => open(selSeg.first_ref)} openLabel="Open first" />
              <EvidenceRef value={refKey(selSeg.last_ref)} label="last" onOpen={() => open(selSeg.last_ref)} openLabel="Open last" />
            </InspectorSection>
          </div>
        </Inspector>
      )}
      {selMark && (
        <Inspector title="Boundary mark" subtitle="Author boundaries · your observation" onClose={() => pickItem(null)}>
          <div className={k.insp} data-testid="mark-detail">
            <InspectorSection title="Mark">
              <Facts
                items={[
                  ["Basis", BASIS_TEXT[selMark.mark.basis] ?? selMark.mark.basis],
                  ["Status", selMark.status === "ok" ? `Current, before position ${selMark.position}` : "Stale: the two messages are no longer adjacent"],
                  ["Reason", selMark.mark.reason],
                ]}
              />
            </InspectorSection>
            <InspectorSection title="Either side">
              <EvidenceRef value={refKey(selMark.mark.before)} label="before" onOpen={() => open(selMark.mark.before)} openLabel="Open before" />
              <EvidenceRef value={refKey(selMark.mark.after)} label="after" onOpen={() => open(selMark.mark.after)} openLabel="Open after" />
            </InspectorSection>
            <div className={k.inspActions}>
              <Button
                small
                disabled={busy}
                onClick={() => void save("marks", marksIn().filter((m) => m.mark_id !== selMark.mark.mark_id)).then((ok) => ok && pickItem(null))}
              >
                Remove mark
              </Button>
            </div>
          </div>
        </Inspector>
      )}
      {selGroup && (
        <Inspector title={selGroup.group.label} subtitle="Author boundaries · your grouping" onClose={() => pickItem(null)}>
          <div className={k.insp} data-testid="group-detail">
            <InspectorSection title="Members">
              {selGroup.members.map((m) => (
                <EvidenceRef
                  key={refKey(m.ref)}
                  value={refKey(m.ref)}
                  label={m.status === "ok" ? `segment ${m.segment}` : "segment no longer marked"}
                  onOpen={() => open(m.ref)}
                  openLabel="Open first message"
                />
              ))}
            </InspectorSection>
            <InspectorSection title="Reason">
              <p className={k.sub}>{selGroup.group.reason}</p>
            </InspectorSection>
            <div className={k.inspActions}>
              <Button
                small
                disabled={busy}
                onClick={() => void save("groups", undefined, groupsIn().filter((g) => g.group_id !== selGroup.group.group_id)).then((ok) => ok && pickItem(null))}
              >
                Remove group
              </Button>
            </div>
          </div>
        </Inspector>
      )}
    </div>
  );
}

function MarkForm({
  unit,
  prev,
  existing,
  busy,
  onAdd,
}: {
  unit: SequenceUnit;
  prev: SequenceUnit | null;
  existing: MarkView | null;
  busy: boolean;
  onAdd: (m: BoundaryMarkIn) => Promise<boolean>;
}) {
  const [basis, setBasis] = useState<BoundaryBasis>("punctuation");
  const [reason, setReason] = useState("");
  useEffect(() => setReason(""), [unit.position]);
  if (!prev) return <p className={k.sub}>The first message has nothing before it to mark.</p>;
  if (existing) return <p className={k.sub}>A boundary is already marked before position {unit.position}. Select it under Boundary marks to remove it.</p>;
  const submit = (x: FormEvent) => {
    x.preventDefault();
    if (!reason.trim()) return;
    void onAdd({ before: prev.ref, after: unit.ref, basis, reason: reason.trim() }).then((ok) => ok && setReason(""));
  };
  return (
    <form className={s.markForm} onSubmit={submit} aria-label="Mark a possible boundary">
      <span className={s.markWhere}>
        Possible boundary between positions {prev.position} and {unit.position}
      </span>
      <label className={s.field}>
        <span>What changes</span>
        <select aria-label="What changes" value={basis} onChange={(x) => setBasis(x.target.value as BoundaryBasis)}>
          {BASIS.map(([v, t]) => (
            <option key={v} value={v}>
              {t}
            </option>
          ))}
        </select>
      </label>
      <label className={`${s.field} ${s.grow}`}>
        <span>Reason</span>
        <input aria-label="Reason" value={reason} maxLength={500} onChange={(x) => setReason(x.target.value)} />
      </label>
      <Button type="submit" small disabled={busy || !reason.trim()}>
        Mark boundary
      </Button>
    </form>
  );
}

function GroupForm({
  segments,
  groups,
  busy,
  onAdd,
}: {
  segments: readonly SequenceSegment[];
  groups: readonly GroupView[];
  busy: boolean;
  onAdd: (g: StyleGroupIn) => Promise<boolean>;
}) {
  const [chosen, setChosen] = useState<Set<number>>(new Set());
  const [reason, setReason] = useState("");
  const used = new Set(groups.flatMap((g) => g.members.filter((m) => m.status === "ok").map((m) => m.segment)));
  const taken = new Set(groups.map((g) => g.group.label));
  const label = LETTERS.map((l) => `Style ${l}`).find((l) => !taken.has(l));
  const eligible = segments.filter((g) => g.status === "sufficient" && !used.has(g.index));
  if (segments.length < 2) return <p className={k.sub}>Mark at least one boundary before grouping segments.</p>;
  if (!label) return <p className={k.sub}>Every group label is in use.</p>;
  const submit = (x: FormEvent) => {
    x.preventDefault();
    const members = segments.filter((g) => chosen.has(g.index)).map((g) => g.first_ref);
    if (members.length < 2 || !reason.trim()) return;
    void onAdd({ label, members, reason: reason.trim() }).then((ok) => {
      if (ok) {
        setChosen(new Set());
        setReason("");
      }
    });
  };
  return (
    <form className={s.markForm} onSubmit={submit} aria-label="Record a style group">
      <span className={s.markWhere}>New group {label}: segments that read alike to you</span>
      <fieldset className={s.members}>
        <legend>Segments (meeting the floor, not yet grouped)</legend>
        {eligible.length === 0 && <span className={k.muted}>None available</span>}
        {eligible.map((g) => (
          <label key={g.index}>
            <input
              type="checkbox"
              checked={chosen.has(g.index)}
              onChange={(x) => {
                const n = new Set(chosen);
                if (x.target.checked) n.add(g.index);
                else n.delete(g.index);
                setChosen(n);
              }}
            />
            Segment {g.index}
          </label>
        ))}
      </fieldset>
      <label className={`${s.field} ${s.grow}`}>
        <span>Reason</span>
        <input aria-label="Group reason" value={reason} maxLength={500} onChange={(x) => setReason(x.target.value)} />
      </label>
      <Button type="submit" small disabled={busy || chosen.size < 2 || !reason.trim()}>
        Record group
      </Button>
    </form>
  );
}
