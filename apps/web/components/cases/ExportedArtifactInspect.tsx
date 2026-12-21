"use client";

// Gap 6 (experimental): "Parse" in the Examination tools of an exported Apple property list,
// Windows registry hive or NTFS $MFT exhibit. The API picks the parser from the file's first
// bytes, reads an immutable copy (the exhibit is never changed) and lists header fields, every
// entry with its byte span, typed non-text values and stored times with their basis, and every
// parse error with its offset. Text and data values are withheld; "Bytes" opens the stored bytes
// (audited) with the entry's decoded value.
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import {
  exportedArtifactsApi,
  type ArtifactTimeField,
  type CaseExportedArtifact,
  type ExportedArtifactPayload,
  type ParsedEntry,
} from "@/lib/api/exportedArtifacts";
import { ExperimentalNotice } from "@/components/ui/States";
import { Timestamp } from "@/components/ui/Timestamp";
import { ArtifactBytes, type BytesOpen } from "./ArtifactBytes";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import c from "./parserCompare.module.css";
import s from "./sqliteInspect.module.css";
import t from "./tools.module.css";

/** Names the Parse section is offered for; the API decides from the first bytes. */
export const EXPORTED_ARTIFACT_NAME =
  /(\.(plist|bplist|hve|hiv|dat)$)|((^|[\\/])(system|software|sam|security|default)$)|((^|[^a-z])\$?mft([^a-z]|$))/i;
const FIRST = 200;

const FORMAT: Record<ExportedArtifactPayload["format"], string> = {
  plist_binary: "Apple property list (binary)",
  plist_xml: "Apple property list (XML)",
  registry_hive: "Windows registry hive",
  ntfs_mft: "NTFS $MFT export",
};
const BASIS: Record<ArtifactTimeField["basis"], string> = {
  apple_absolute_2001_utc: "seconds since 2001-01-01 UTC (stored double)",
  iso8601_utc_as_written: "ISO 8601 text as written, read as UTC",
  windows_filetime_utc: "FILETIME, 100 ns since 1601-01-01 UTC",
};
const STATE: Record<string, string> = {
  in_use: "In use",
  not_in_use: "Not in use (flag clear)",
  bad_signature: "BAAD signature",
  unknown_signature: "Unknown signature",
  allocated: "Allocated",
  unallocated_status_unknown: "Unallocated, status unknown",
  non_resident: "Non-resident (runs not followed)",
  resident: "Resident",
};
const REASON: Record<string, string> = {
  parse_errors: "the parser recorded errors (listed below)",
  budget_exhausted: "the parse stopped at its work budget",
  list_truncated: "a list was cut at its limit",
};

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "shown"; data: CaseExportedArtifact }
  | { status: "failed"; message: string };

function buttonLabel(status: State["status"], done: boolean): string {
  if (status === "loading") return "Parsing…";
  return done ? "Parse again" : "Parse";
}

function failure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "unsupported_format")
      return "Not parsed: the first bytes are not a property list, registry hive or $MFT export.";
    if (err.code === "source_unavailable") return "The exhibit can’t be read as it was added.";
    if (err.code === "snapshot_changed") return "The case changed since this was opened: select the exhibit again.";
  }
  return errorText(err, "The file could not be parsed.");
}

function Value({ entry }: { entry: ParsedEntry }) {
  if (entry.value_kind === "text" || entry.value_kind === "bytes")
    return (
      <span className={e.sub} data-field="withheld">
        {entry.value_kind === "text" ? "Text" : "Data"} withheld: {entry.value_bytes} bytes · #{entry.value_digest}
      </span>
    );
  if (entry.value_kind === "container") return <span className={e.sub}>{entry.n_children ?? 0} children</span>;
  if (entry.value_kind === "time" || entry.value == null) return null;
  return (
    <span className={a.mono} data-field="value">
      {String(entry.value)}
    </span>
  );
}

function Times({ times }: { times: ArtifactTimeField[] }) {
  return (
    <>
      {times.map((x) => (
        <span key={`${x.name}:${x.offset}`} className={e.sub} data-time={x.name}>
          {x.name.replaceAll("_", " ")}: {x.utc ? <Timestamp value={x.utc} /> : "not set or out of range"} · raw{" "}
          <span className={a.mono}>{String(x.raw)}</span> · {BASIS[x.basis]} · byte {x.offset}
        </span>
      ))}
    </>
  );
}

function Entries({ payload, onOpen }: { payload: ExportedArtifactPayload; onOpen: (o: BytesOpen) => void }) {
  const [kind, setKind] = useState("");
  const [find, setFind] = useState("");
  const [all, setAll] = useState(false);
  const kinds = useMemo(() => [...new Set(payload.entries.map((x) => x.kind))], [payload]);
  const q = find.trim().toLowerCase();
  const rows = payload.entries.filter((x) => (!kind || x.kind === kind) && (!q || x.path.toLowerCase().includes(q)));
  const shown = all ? rows : rows.slice(0, FIRST);
  return (
    <>
      <div className={m.head}>
        <h4 className={c.sub}>
          Entries ({rows.length}
          {rows.length !== payload.n_entries ? ` of ${payload.n_entries}` : ""})
        </h4>
        <div className={m.headTools}>
          <label className={m.small}>
            Kind{" "}
            <select value={kind} onChange={(ev) => setKind(ev.target.value)} aria-label="Entry kind">
              <option value="">All kinds</option>
              {kinds.map((k) => (
                <option key={k} value={k}>
                  {k}
                </option>
              ))}
            </select>
          </label>
          <label className={m.small}>
            Path{" "}
            <input type="search" value={find} onChange={(ev) => setFind(ev.target.value)} aria-label="Find a path" />
          </label>
        </div>
      </div>
      {payload.n_entries === 0 ? (
        <p className={m.muted}>No entries were read.</p>
      ) : (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Parsed entries with byte offsets" data-testid="artifact-entries">
            <thead>
              <tr>
                <th scope="col">Entry</th>
                <th scope="col">Where</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((x) => (
                <tr key={x.index} data-path={x.path} data-kind={x.kind} data-state={x.state ?? undefined}>
                  <td>
                    <span className={a.mono}>{x.path}</span>
                    <span className={e.sub}>
                      {x.kind} · {x.type_name}
                      {x.state ? ` · ${STATE[x.state] ?? x.state}` : ""}
                    </span>
                    <Value entry={x} />
                    <Times times={x.times} />
                  </td>
                  <td>
                    <span className={e.sub} data-field="span">
                      byte {x.offset}, {x.length} bytes
                    </span>
                    {x.data_offset != null && (
                      <span className={e.sub} data-field="data">
                        value at byte {x.data_offset}
                        {x.data_length != null ? `, ${x.data_length} bytes` : ""}
                      </span>
                    )}
                    <button
                      type="button"
                      className={a.pivot}
                      aria-label={`Bytes of ${x.path}`}
                      onClick={() => onOpen({ want: { entry: x.index }, title: `${x.path} · byte ${x.offset}` })}
                    >
                      Bytes
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rows.length > FIRST && (
        <button type="button" className={a.pivot} onClick={() => setAll(!all)}>
          {all ? `Show the first ${FIRST}` : `Show all ${rows.length}`}
        </button>
      )}
      {payload.entries_truncated && (
        <p className={m.small}>
          Listing the first {payload.entries.length} of {payload.n_entries} entries.
        </p>
      )}
    </>
  );
}

function Errors({ payload, onOpen }: { payload: ExportedArtifactPayload; onOpen: (o: BytesOpen) => void }) {
  return (
    <>
      <h4 className={c.sub}>Parse errors ({payload.n_errors})</h4>
      {payload.n_errors === 0 ? (
        <p className={m.muted}>None.</p>
      ) : (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Parse errors" data-testid="artifact-errors">
            <thead>
              <tr>
                <th scope="col">Error</th>
                <th scope="col">Where</th>
              </tr>
            </thead>
            <tbody>
              {payload.errors.map((x, i) => (
                <tr key={i} data-code={x.code} data-offset={x.offset}>
                  <td>
                    {x.message}
                    <span className={e.sub}>{x.code}</span>
                  </td>
                  <td>
                    byte {x.offset}
                    {x.length != null ? `, ${x.length} bytes` : ""}
                    {x.entry != null && <span className={e.sub}>in {payload.entries[x.entry]?.path ?? `entry ${x.entry}`}</span>}{" "}
                    <button
                      type="button"
                      className={a.pivot}
                      aria-label={`Bytes at error ${x.code} offset ${x.offset}`}
                      onClick={() => onOpen({ want: { error: i }, title: `${x.code} · byte ${x.offset}` })}
                    >
                      Bytes
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

export function ExportedArtifactInspect({ caseId, fileId }: { caseId: string; fileId: string }) {
  const [state, setState] = useState<State>({ status: "idle" });
  const [open, setOpen] = useState<BytesOpen | null>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);
  const run = async () => {
    setState({ status: "loading" });
    setOpen(null);
    try {
      const data = await exportedArtifactsApi.parse(caseId, fileId);
      if (live.current) setState({ status: "shown", data });
    } catch (err) {
      if (live.current) setState({ status: "failed", message: failure(err) });
    }
  };
  const result = state.status === "shown" ? state.data.result : null;
  const payload = result?.payload ?? null;
  return (
    <section className={t.tool} aria-label="Exported artifact" data-testid="artifact-parse">
      <h4 className={t.title}>Exported artifact</h4>
      <ExperimentalNotice gate="Format parsers checked on synthetic known-answer fixtures only: no independent tool comparison on real exports yet." />
      <p className={m.small}>
        Reads a property list, registry hive or $MFT export from its bytes. The exhibit is not changed; text values open only in the
        byte view.
      </p>
      <div className={s.controls}>
        <button type="button" className={e.action} onClick={() => void run()} disabled={state.status === "loading"}>
          {buttonLabel(state.status, payload != null)}
        </button>
      </div>
      {state.status === "failed" && (
        <p className={e.warn} role="alert" data-testid="artifact-failed">
          {state.message}
        </p>
      )}
      {payload && result && (
        <>
          <p className={m.warnNote} data-testid="artifact-notice">
            {payload.notice}
          </p>
          {result.status !== "ready" && (
            <p className={m.warnNote} data-testid="artifact-partial">
              Partial: {result.reasons.map((r) => REASON[r] ?? r.replaceAll("_", " ")).join("; ")}.
            </p>
          )}
          <dl className={e.meta}>
            <dt>Format</dt>
            <dd data-field="format">{FORMAT[payload.format]}</dd>
            <dt>Parser</dt>
            <dd>
              {payload.parser} {payload.parser_version}
            </dd>
            <dt>Bytes read</dt>
            <dd>
              {payload.n_bytes.toLocaleString("en-GB")} <span className={a.mono}>SHA-256 {payload.file_sha256}</span>
            </dd>
          </dl>
          <h4 className={c.sub}>Header ({payload.header.length})</h4>
          <div className={m.tableWrap}>
            <table className={m.table} aria-label="Header fields" data-testid="artifact-header">
              <thead>
                <tr>
                  <th scope="col">Field</th>
                  <th scope="col">Value</th>
                </tr>
              </thead>
              <tbody>
                {payload.header.map((f) => (
                  <tr key={`${f.name}:${f.offset}`} data-name={f.name}>
                    <td>
                      {f.name.replaceAll("_", " ")}
                      <span className={e.sub}>
                        byte {f.offset}
                        {f.length ? `, ${f.length} bytes` : ""}
                      </span>
                    </td>
                    <td>
                      <span className={a.mono}>{String(f.value)}</span>
                      {f.raw_hex && <span className={e.sub}>raw {f.raw_hex}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {payload.header_times.length > 0 && <Times times={payload.header_times} />}
          <Errors payload={payload} onOpen={setOpen} />
          <Entries key={result.result_id} payload={payload} onOpen={setOpen} />
          {open && <ArtifactBytes caseId={caseId} fileId={fileId} open={open} onClose={() => setOpen(null)} />}
        </>
      )}
    </section>
  );
}
