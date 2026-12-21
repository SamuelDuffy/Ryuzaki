"use client";

// Evidence > Import check (M1). For every exhibit: where each source line of the stored export
// went (parsed into a message, joined to one, skipped, unknown, malformed), whether those classes
// add up, whether the importer and the manifest agree, and the listed lines with their reason.
// Files no reader covers and intake items that never became exhibits stay listed with their
// reason. Metadata only, until the examiner opens source lines: that view is recorded by the API
// before it returns, held for this selection only and addressed in the URL by ids and numbers
// (ie, iu, m), so reopening the case opens the same lines.
import { useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import { importCheckApi, type CaseImportCheck, type ExhibitImportCheck, type ImportIssue, type ImportSourceView, type PendingIntakeItem } from "@/lib/api/importCheck";
import { parseRef } from "@/lib/evidenceView";
import { useLoad, useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, DataTable, Facts, HelpTip, Inspector, InspectorSection, Panel, type Column } from "@/components/ui";
import s from "./importCheck.module.css";

const STATUS: Record<ExhibitImportCheck["status"], string> = {
  reconciled: "Reconciled",
  mismatch: "Does not reconcile",
  unsupported: "Unsupported",
  not_covered: "Not covered",
  unavailable: "Unavailable",
};
const NOT_CHECKED: Record<string, string> = {
  no_reader_for_type: "No reader for this file type. Kept as added, with its hash and size.",
  no_adapter_for_format: "Readable, but the import check does not cover this format yet.",
  source_missing: "The kept file is missing.",
  source_inaccessible: "The kept file cannot be opened.",
  source_changed: "The kept file no longer matches its recorded hash.",
  source_unreadable: "The kept file cannot be read by its importer.",
};
const REASON: Record<string, string> = {
  system_notice: "System notice with no sender (joins, leaves, encryption notice): skipped",
  before_first_header: "Not a message header, before the first one: not read",
  unreadable_timestamp: "Header date or time does not exist: message kept with no time",
  damaged_header: "Begins like a header but is not one: joined to the previous message as text",
};
const CATEGORY: Record<ImportIssue["category"], string> = { skipped: "Skipped", unknown: "Unknown", malformed: "Malformed" };
const INTAKE: Record<string, string> = {
  not_utf8: "The bytes are not UTF-8 text",
  invalid_json: "Not valid JSON",
  unreadable: "The importer could not read it",
  too_large: "Larger than the case file limit",
  digest_mismatch: "The bytes differ from the declared digest",
  type_mismatch_refused: "The bytes contradict the declared type",
  label_unavailable: "No exhibit label available",
  case_full: "The case is full",
};
const CLASS: Record<string, string> = {
  message_start: "Message headers (one per parsed message)",
  continuation: "Continuation lines joined to a message",
  system_notice: "System notices",
  unrecognised: "Unrecognised lines",
  blank: "Blank lines before the first header",
};
const EXCLUDED: Record<string, string> = { media: "Media placeholder", system: "Deletion notice", empty: "Empty", quote: "Quoted text", forward: "Forwarded", bot: "Bot" };

function shownData<T>(state: { kind: string; data?: T; prev?: T | null }): T | null {
  if (state.kind === "ready") return state.data ?? null;
  if (state.kind === "loading") return state.prev ?? null;
  return null;
}

function dayOrder(notes: readonly string[]) {
  if (notes.includes("day_first")) return "Day first (a header's first field is over 12)";
  if (notes.includes("month_first")) return "Month first (no first field over 12)";
  return "—";
}

const n = (v: number | null | undefined) => (v === null || v === undefined ? "—" : v.toLocaleString("en-GB"));

export default function ImportCheckView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const [state, retry] = useLoad<CaseImportCheck>(`${caseId}:${w.epoch}`, () => importCheckApi.check(caseId), "The import check could not be read.");
  const data = shownData(state);
  const names = new Map((w.manifest?.exhibit_files?.files ?? []).map((f) => [f.file_id, f.filename]));
  const msg = parseRef(w.loc.params.m);
  const openId = w.loc.params.ie ?? msg?.fileId ?? data?.exhibits.find((x) => x.counts)?.file_id ?? null;
  const open = data?.exhibits.find((x) => x.file_id === openId) ?? null;

  const cols: Column<ExhibitImportCheck>[] = [
    { id: "ex", header: "Exhibit", cell: (x) => <span className={s.ex}><b>{x.file_id}</b> {names.get(x.file_id) ?? ""}</span>, sortValue: (x) => Number(x.file_id.slice(1)) },
    { id: "reader", header: "Read as", cell: (x) => x.format ?? x.importer, width: "130px" },
    { id: "status", header: "Status", cell: (x) => <span data-status={x.status}>{STATUS[x.status]}</span>, width: "150px" },
    { id: "src", header: "Source lines", cell: (x) => n(x.counts?.n_source_units), align: "end", width: "100px" },
    { id: "parsed", header: "Parsed", cell: (x) => n(x.counts?.n_parsed), align: "end", width: "80px" },
    { id: "skipped", header: "Skipped", cell: (x) => n(x.counts?.n_skipped), align: "end", width: "80px" },
    { id: "unknown", header: "Unknown", cell: (x) => n(x.counts?.n_unknown), align: "end", width: "84px" },
    { id: "malformed", header: "Malformed", cell: (x) => n(x.counts?.n_malformed), align: "end", width: "92px" },
  ];

  return (
    <div className={s.view}>
      <Panel
        title="Imported exhibits"
        titleId="imports-h"
        flush
        meta={data ? `${data.exhibits.length} exhibits · formats checked: ${data.formats_covered.join(", ")}` : undefined}
        help={
          <HelpTip title="Import check">
            Each exhibit is read again from its kept bytes and every source line is accounted for. Nothing is dropped silently: skipped, unknown and malformed lines are listed
            with their reason, and files no reader covers stay here with theirs.
          </HelpTip>
        }
      >
        {state.kind === "error" && (
          <AvailabilityState kind="error" title="The import check could not be read." role="alert" inline action={{ label: "Try again", onClick: retry }}>
            {state.message}
          </AvailabilityState>
        )}
        {!data && state.kind !== "error" && <p className={s.note}>Reading…</p>}
        {data && (
          <DataTable
            caption="Imported exhibits"
            hideCaption
            data-testid="import-exhibits"
            columns={cols}
            rows={[...data.exhibits]}
            rowKey={(x) => x.file_id}
            activeKey={openId}
            onActiveChange={(k) => k && w.go({ merge: { ie: k, iu: undefined, m: undefined } })}
            rowAttrs={(x) => ({ "data-exhibit": x.file_id, "data-status": x.status })}
            empty="No exhibits yet. Add files from the filters column > Add exhibit."
          />
        )}
      </Panel>
      {data && data.intake.length > 0 && <IntakeLeft items={[...data.intake]} />}
      {open && <ExhibitDetail x={open} name={names.get(open.file_id) ?? ""} />}
      {data && <SourceInspector data={data} />}
    </div>
  );
}

function IntakeLeft({ items }: { items: PendingIntakeItem[] }) {
  const cols: Column<PendingIntakeItem>[] = [
    { id: "name", header: "File", cell: (i) => i.client_name || i.item_id },
    { id: "type", header: "Detected type", cell: (i) => i.detected_type ?? "—", width: "120px" },
    { id: "sha", header: "SHA-256", cell: (i) => <span className={s.mono}>{i.sha256?.slice(0, 12) ?? "—"}</span>, width: "130px" },
    { id: "state", header: "State", cell: (i) => i.state.replace(/_/g, " "), width: "120px" },
    { id: "why", header: "Reason", cell: (i) => (i.failure_code ? INTAKE[i.failure_code] ?? i.failure_code : "—") },
  ];
  return (
    <Panel title="Not added as exhibits" titleId="imports-intake-h" flush meta={`${items.length}`} help={<HelpTip title="Not added">Intake items that did not become exhibits. Their bytes stay in the intake queue, where they can be retried.</HelpTip>}>
      <DataTable caption="Intake items not added" hideCaption data-testid="import-intake" columns={cols} rows={items} rowKey={(i) => `${i.batch_id}/${i.item_id}`} rowAttrs={(i) => ({ "data-state": i.state, "data-code": i.failure_code ?? undefined })} />
    </Panel>
  );
}

function ExhibitDetail({ x, name }: { x: ExhibitImportCheck; name: string }) {
  const w = useWorkspace();
  if (!x.counts || !x.checks) {
    return (
      <Panel title={`${x.file_id} · ${STATUS[x.status]}`} titleId="imports-detail-h" data-testid="import-detail">
        <p className={s.reason} data-reason={x.reason ?? ""}>{NOT_CHECKED[x.reason ?? ""] ?? x.reason}</p>
        <Facts items={[["File", name || "—"], ["SHA-256", <span key="h" className={s.mono}>{x.file_sha256}</span>], ["Size", `${n(x.n_bytes)} bytes`]]} />
      </Panel>
    );
  }
  const c = x.counts;
  const checks: [string, string, boolean][] = [
    ["Lines add up", `${Object.values(c.unit_classes).reduce((a, b) => a + b, 0).toLocaleString("en-GB")} classified of ${n(c.n_source_units)} source lines`, x.checks.units_balance],
    ["Importer agrees", "Rebuilding every message from its lines gives the importer's messages", x.checks.importer_agrees],
    ["Manifest agrees", `The manifest counts ${n(x.manifest_n_artifacts)} messages; ${n(c.n_parsed)} parsed`, x.checks.manifest_agrees],
  ];
  const classes = Object.entries(c.unit_classes);
  const excluded = Object.entries(c.excluded);
  const issueCols: Column<ImportIssue>[] = [
    { id: "line", header: "Line", cell: (i) => i.span.start, sortValue: (i) => i.span.start, align: "end", width: "72px" },
    { id: "cat", header: "Outcome", cell: (i) => CATEGORY[i.category], width: "100px" },
    { id: "why", header: "Reason", cell: (i) => REASON[i.reason] ?? i.reason },
    { id: "row", header: "Message row", cell: (i) => (i.row_index === null || i.row_index === undefined ? "—" : i.row_index), align: "end", width: "110px" },
    {
      id: "open",
      header: "Original",
      cell: (i) => (
        <Button small variant="ghost" icon="external" onClick={() => w.go({ merge: { ie: x.file_id, iu: String(i.span.start), m: undefined } })}>
          Open line {i.span.start}
        </Button>
      ),
      width: "130px",
    },
  ];
  return (
    <Panel title={`${x.file_id} · ${STATUS[x.status]}`} titleId="imports-detail-h" data-testid="import-detail" flush meta={name}>
      <div className={s.pad}>
        <Facts
          items={[
            ["Format", `${x.format} (${x.adapter_revision})`],
            ["Times", x.time_basis === "zoneless" ? "As written on the device, no zone (read as UTC for ordering)" : x.time_basis ?? "—"],
            ["Day order", dayOrder(x.notes)],
            ["Byte offsets", x.notes.includes("no_byte_offsets") ? "None (UTF-16 file: line numbers only)" : "Exact, of the stored bytes"],
            ["SHA-256", <span key="h" className={s.mono}>{x.file_sha256}</span>],
          ]}
        />
      </div>
      <table className={s.table} aria-label="Reconciliation checks" data-testid="import-checks">
        <thead>
          <tr><th scope="col">Check</th><th scope="col">Basis</th><th scope="col">Result</th></tr>
        </thead>
        <tbody>
          {checks.map(([k, basis, ok]) => (
            <tr key={k} data-ok={ok ? "true" : "false"}>
              <th scope="row">{k}</th><td>{basis}</td><td>{ok ? "Holds" : "Fails"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className={s.cols}>
        <table className={s.table} aria-label="Source lines by class" data-testid="import-classes">
          <thead>
            <tr><th scope="col">Source lines</th><th scope="col" className={s.num}>Lines</th></tr>
          </thead>
          <tbody>
            {classes.map(([k, v]) => (
              <tr key={k} data-class={k}><th scope="row">{CLASS[k] ?? k}</th><td className={s.num}>{n(v)}</td></tr>
            ))}
            <tr><th scope="row">Total</th><td className={s.num}>{n(c.n_source_units)}</td></tr>
          </tbody>
        </table>
        <table className={s.table} aria-label="Parsed messages by use" data-testid="import-use">
          <thead>
            <tr><th scope="col">Parsed messages</th><th scope="col" className={s.num}>Messages</th></tr>
          </thead>
          <tbody>
            <tr data-use="eligible"><th scope="row">Eligible for analysis</th><td className={s.num}>{n(c.n_eligible)}</td></tr>
            {excluded.map(([k, v]) => (
              <tr key={k} data-use={k}><th scope="row">Excluded: {EXCLUDED[k] ?? k}</th><td className={s.num}>{n(v)}</td></tr>
            ))}
            <tr><th scope="row">Total</th><td className={s.num}>{n(c.n_parsed)}</td></tr>
          </tbody>
        </table>
      </div>
      <h3 className={s.h3} id="imports-issues-h">
        Skipped, unknown and malformed lines <span className={s.muted}>{x.n_issues > x.issues.length ? `first ${x.issues.length} of ${n(x.n_issues)}` : n(x.n_issues)}</span>
      </h3>
      <DataTable
        caption="Skipped, unknown and malformed lines"
        hideCaption
        data-testid="import-issues"
        columns={issueCols}
        rows={[...x.issues]}
        rowKey={(i) => `${i.span.start}:${i.reason}`}
        rowAttrs={(i) => ({ "data-line": String(i.span.start), "data-reason": i.reason })}
        empty="Every line was read as a message or part of one."
        maxHeight="420px"
      />
    </Panel>
  );
}

function SourceInspector({ data }: { data: CaseImportCheck }) {
  const w = useWorkspace();
  const caseId = data.case_id;
  const msg = parseRef(w.loc.params.m);
  const unit = w.loc.params.iu ? Number(w.loc.params.iu) : null;
  const fileId = msg?.fileId ?? (unit ? w.loc.params.ie : undefined);
  const x = data.exhibits.find((e) => e.file_id === fileId);
  const key = x && (msg || unit) ? `${x.file_id}:${x.parse_revision}:${msg ? `m${msg.rowIndex}` : `u${unit}`}` : null;
  const [view, setView] = useState<{ key: string; v: ImportSourceView } | { key: string; error: string } | null>(null);

  useEffect(() => {
    if (!key || !x) return;
    let live = true;
    const body = msg
      ? { ref: { case_id: caseId, file_id: x.file_id, file_sha256: x.file_sha256, parse_revision: msg.parseRevision, locator: { kind: "message" as const, row_index: msg.rowIndex } } }
      : { unit: { file_id: x.file_id, file_sha256: x.file_sha256, parse_revision: x.parse_revision, unit: unit as number } };
    importCheckApi
      .source(caseId, body)
      .then((v) => live && setView({ key, v }))
      .catch((err) => live && setView({ key, error: errorText(err, "The source lines could not be read.") }));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  if (!key) return null;
  const close = () => w.go({ merge: { iu: undefined, m: undefined } });
  const cur = view?.key === key ? view : null;
  return (
    <Inspector title={msg ? `Source of message ${msg.rowIndex}` : `Source line ${unit}`} subtitle={`${fileId} · original as stored`} onClose={close}>
      <div data-testid="import-source">
        {!cur && <p className={s.note}>Reading the stored lines…</p>}
        {cur && "error" in cur && (
          <AvailabilityState kind="unavailable" title="These source lines are not available." role="alert" inline>
            {cur.error}
          </AvailabilityState>
        )}
        {cur && "v" in cur && <SourceLines v={cur.v} />}
      </div>
    </Inspector>
  );
}

function SourceLines({ v }: { v: ImportSourceView }) {
  const sp = v.span;
  return (
    <>
      <InspectorSection title="Position" help={<HelpTip title="Position" align="end">Lines and bytes of the file as stored. The digest is of exactly the cited bytes, so the same reference shows the same bytes every time the case is opened.</HelpTip>}>
        <Facts
          items={[
            ["Exhibit", v.file_id],
            ["Message row", v.row_index ?? "—"],
            ["Lines", <span key="l" data-testid="source-lines">{sp.start === sp.end ? `${sp.start}` : `${sp.start}–${sp.end}`}</span>],
            ["Bytes", <span key="b" data-testid="source-bytes" className={s.mono}>{sp.byte_start === null || sp.byte_start === undefined ? "not placed (UTF-16)" : `[${sp.byte_start}, ${sp.byte_end})`}</span>],
            ["SHA-256 of these bytes", <span key="h" data-testid="source-sha" className={s.mono}>{v.span_sha256 ?? "—"}</span>],
          ]}
        />
        {v.view_differs && <p className={s.note}>The stored text is not in composed Unicode form, so the parsed message text differs from these bytes. Shown here exactly as stored.</p>}
      </InspectorSection>
      <InspectorSection title="Stored lines" help={<HelpTip title="Stored lines" align="end">The cited lines with two lines of context either side, decoded as written. Opening them is recorded in the case history.</HelpTip>}>
        <table className={s.lines} aria-label="Stored source lines">
          <thead>
            <tr><th scope="col">Line</th><th scope="col">Text as stored</th></tr>
          </thead>
          <tbody>
            {v.units.map((x) => (
              <tr key={x.number} data-in-span={x.in_span ? "true" : "false"} data-kind={x.kind} aria-current={x.in_span ? "true" : undefined}>
                <th scope="row" className={s.num}>{x.number}</th>
                <td><span className={x.in_span ? s.cited : s.context}>{x.text || " "}</span>{x.truncated && <span className={s.muted}> (cut)</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </InspectorSection>
    </>
  );
}
