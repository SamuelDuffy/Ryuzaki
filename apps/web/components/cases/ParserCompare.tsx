"use client";

// BT07 (experimental): "Parser comparison" in the exhibit detail of an SMS-backup XML export.
// Two independent parsers read the kept bytes; this shows their counts side by side and every
// finding in a labelled table with its source link (row, byte offset, line). Read-only: nothing
// about the exhibit changes. Free text and identifiers are shown as a digest and a length, never
// as text. Agreement between the parsers is not completeness, and the notice says so.
import { useMemo, useRef, useEffect, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import {
  parserCompareApi,
  type CaseParserCompare,
  type FieldView,
  type FindingKind,
  type ParserComparePayload,
  type ParserFinding,
  type ParserSummary,
} from "@/lib/api/parserCompare";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import c from "./parserCompare.module.css";
import { ExperimentalNotice } from "@/components/ui/States";
import t from "./tools.module.css";

const KIND: Record<FindingKind, string> = {
  only_in_one_parser: "Read by one parser only",
  field_disagreement: "Values differ",
  conversion: "Declared conversion",
  unreadable_row: "Row unreadable",
  field_unreadable: "Value unreadable",
  unplaced_time: "Time has no zone",
  unparsed_remainder: "Rest of file not parsed",
  unknown_field: "Unknown field",
  unknown_element: "Unknown element",
  unread_attachment: "Attachment parts not read",
  duplicate_id: "Duplicate id",
  source_normalization: "Changed by XML rules (visible in the bytes only)",
  count_mismatch: "Count differs from the one declared",
  unterminated_document: "File ends early",
};
const WHO: Record<string, string> = { stream: "Stream", dom: "DOM", both: "Both" };
const NOT_READ: Record<FieldView["status"], string> = { ok: "read", absent: "absent", unreadable: "unreadable", unplaced: "no zone" };

const MEASURES: { label: string; get: (p: ParserSummary) => string | number }[] = [
  { label: "Rows read", get: (p) => p.records_read },
  { label: "Rows found unreadable", get: (p) => p.unreadable_rows },
  { label: "Rows only the other parser read", get: (p) => p.not_read_but_other_did },
  { label: "Rows with a declared conversion", get: (p) => p.rows_with_conversions },
  { label: "Times with no zone, left unplaced", get: (p) => p.unplaced_times },
  { label: "Rows with an unknown field", get: (p) => p.unknown_field_rows },
  { label: "Rows with attachment parts not read", get: (p) => p.unread_attachment_rows },
  { label: "Stopped before the end of the file", get: (p) => (p.stopped_early ? "yes" : "no") },
];

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "shown"; data: CaseParserCompare }
  | { status: "failed"; message: string };

function failure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "not_this_format") return "This file is not an SMS-backup XML export, so there is nothing to compare.";
    if (err.code === "source_unavailable") return "This exhibit can’t be read as it was added.";
    if (err.code === "snapshot_changed") return "The case changed since this was opened: select the exhibit again.";
  }
  return errorText(err, "The parsers could not be compared.");
}

function reading(v: FieldView | null | undefined): string {
  if (!v) return "–";
  if (v.status !== "ok") return NOT_READ[v.status];
  if (v.shown != null) return v.shown;
  return v.digest ? `#${v.digest}, ${v.length ?? 0} characters` : "read";
}

function where(f: ParserFinding): string {
  const l = f.link;
  if (!l) return "whole file";
  return [
    l.ordinal != null ? `row ${l.ordinal}` : "whole file",
    l.byte_offset != null ? `byte ${l.byte_offset}` : null,
    l.line != null ? `line ${l.line}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

function buttonLabel(status: State["status"], done: boolean): string {
  if (status === "loading") return "Comparing…";
  return done ? "Compare again" : "Compare parsers";
}

function Counts({ payload }: { payload: ParserComparePayload }) {
  const normalized = payload.counts.filter((x) => x.kind === "source_normalization").reduce((n, x) => n + x.count, 0);
  return (
    <table className={m.table} aria-label="Counts per parser" data-testid="parser-counts">
      <thead>
        <tr>
          <th scope="col">Measure</th>
          {payload.parsers.map((p) => (
            <th key={p.parser} scope="col" data-parser={p.parser}>
              {WHO[p.parser]} parser
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {MEASURES.map((x) => (
          <tr key={x.label}>
            <th scope="row">{x.label}</th>
            {payload.parsers.map((p) => (
              <td key={p.parser}>{x.get(p)}</td>
            ))}
          </tr>
        ))}
        <tr>
          <th scope="row">Changed by XML rules, both parsers (values)</th>
          <td colSpan={2}>{normalized}</td>
        </tr>
      </tbody>
    </table>
  );
}

function Readings({ f }: { f: ParserFinding }) {
  if (f.stream || f.dom)
    return (
      <>
        <span className={e.sub}>Stream: {reading(f.stream)}</span>
        <span className={e.sub}>DOM: {reading(f.dom)}</span>
      </>
    );
  if (f.ordinals.length) return <span className={e.sub}>rows {f.ordinals.join(", ")}</span>;
  return <>–</>;
}

function FindingRow({ f, onlyRow, onPivot }: { f: ParserFinding; onlyRow: number | null; onPivot: (o: number) => void }) {
  const ordinal = f.link?.ordinal ?? null;
  const detail = [f.parser ? WHO[f.parser] : null, f.field, f.code?.replaceAll("_", " ")].filter(Boolean).join(" · ");
  return (
    <tr data-kind={f.kind} data-row={ordinal ?? ""} data-parser={f.parser ?? ""}>
      <td>{ordinal ?? "–"}</td>
      <td>
        {KIND[f.kind]}
        <span className={e.sub}>{detail}</span>
      </td>
      <td>
        <Readings f={f} />
      </td>
      <td>
        <span className={m.small}>{where(f)}</span>
        {ordinal != null && onlyRow !== ordinal && (
          <button type="button" className={a.pivot} onClick={() => onPivot(ordinal)}>
            Only row {ordinal}
          </button>
        )}
      </td>
    </tr>
  );
}

function Findings({ payload }: { payload: ParserComparePayload }) {
  const [kind, setKind] = useState("");
  const [onlyRow, setOnlyRow] = useState<number | null>(null);
  const kinds = useMemo(() => [...new Set(payload.findings.map((f) => f.kind))], [payload]);
  const rows = payload.findings.filter((f) => (!kind || f.kind === kind) && (onlyRow == null || f.link?.ordinal === onlyRow));
  if (payload.n_findings === 0)
    return (
      <p className={m.muted} data-state="empty">
        The two parsers read every row alike and found nothing to report. That does not show the export is complete.
      </p>
    );
  return (
    <>
      <div className={m.head}>
        <h4 className={c.sub}>
          Findings ({rows.length}
          {rows.length !== payload.n_findings ? ` of ${payload.n_findings}` : ""})
        </h4>
        <div className={m.headTools}>
          <label className={m.small}>
            Show{" "}
            <select value={kind} onChange={(ev) => setKind(ev.target.value)} aria-label="Finding type">
              <option value="">All findings</option>
              {kinds.map((k) => (
                <option key={k} value={k}>
                  {KIND[k]}
                </option>
              ))}
            </select>
          </label>
          {onlyRow != null && (
            <button type="button" className={a.pivot} onClick={() => setOnlyRow(null)}>
              Show every row
            </button>
          )}
        </div>
      </div>
      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Parser disagreements and findings" data-testid="parser-findings">
          <thead>
            <tr>
              <th scope="col">Row</th>
              <th scope="col">Finding</th>
              <th scope="col">Stream / DOM reading</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((f, i) => (
              <FindingRow key={i} f={f} onlyRow={onlyRow} onPivot={setOnlyRow} />
            ))}
          </tbody>
        </table>
      </div>
      {payload.findings_truncated && (
        <p className={m.small}>
          Showing the first {payload.findings.length} of {payload.n_findings} findings.
        </p>
      )}
    </>
  );
}

export function ParserCompare({ caseId, fileId }: { caseId: string; fileId: string }) {
  const [state, setState] = useState<State>({ status: "idle" });
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const run = async () => {
    setState({ status: "loading" });
    try {
      const data = await parserCompareApi.run(caseId, fileId);
      if (live.current) setState({ status: "shown", data });
    } catch (err) {
      if (live.current) setState({ status: "failed", message: failure(err) });
    }
  };

  const payload = state.status === "shown" ? state.data.result.payload : null;
  return (
    <section className={t.tool} aria-label="Parser comparison" data-testid="parser-compare">
      <h4 className={t.title}>Parser comparison</h4>
      <ExperimentalNotice gate="Two parsers compared on this file only: a disagreement shows where to look, not which parser is right." />
      <p className={m.small}>
        Reads this export with two independent parsers (streaming and DOM) and lists where they differ, what each converted, and
        what neither could read. The exhibit is not changed.
      </p>
      {state.status === "failed" && (
        <p className={e.warn} role="alert">
          {state.message}
        </p>
      )}
      {payload ? (
        <>
          <p className={m.warnNote} data-testid="parser-notice">
            {payload.notice}
          </p>
          <p className={m.small}>
            {payload.declared_count != null ? `The file declares ${payload.declared_count} records. ` : "The file declares no record count. "}
            Shared library: {payload.shared_library}.
          </p>
          <Counts payload={payload} />
          <Findings key={state.status === "shown" ? state.data.result.result_id : "none"} payload={payload} />
        </>
      ) : null}
      <div className={e.openRow}>
        <button type="button" className={e.action} onClick={() => void run()} disabled={state.status === "loading"}>
          {buttonLabel(state.status, payload != null)}
        </button>
      </div>
    </section>
  );
}
