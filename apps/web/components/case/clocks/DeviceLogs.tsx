"use client";

// BT01 (experimental): the case's device logs as a table, and the declaration form that adds one.
// The examiner says how the CSV is read (which header column holds the native time, the record
// id and the event, how the time is written and quantized); the bytes are kept unchanged and
// nothing is converted. Only the header row is read in the browser, to offer its column names.
import { useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type { DeviceLogDeclaration, DeviceLogOut } from "@/lib/api/types";
import { Button, DataTable, HelpTip, Panel, type Column } from "@/components/ui";
import { DeclForm, ErrorLine, Field, FieldGroup, Note, examClass as x } from "../examine/ExamParts";
import c from "./clocks.module.css";

const KIND: Record<string, string> = {
  video_event_log: "Video event log",
  audio_event_log: "Audio event log",
  access_control_log: "Access control log",
  other_device_log: "Other device log",
};
const FORMAT: Record<string, string> = {
  iso_local: "YYYY-MM-DD HH:MM:SS",
  dmy_local: "DD/MM/YYYY HH:MM:SS",
  seconds: "seconds counter",
};
const ROUNDING: Record<string, string> = { nearest: "nearest", floor: "truncated" };

/** The header row's column names (RFC 4180 quoting), from the first 64 KiB of the file. */
export function headerColumns(text: string): string[] {
  const out: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    if (quoted) {
      if (ch === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (ch === '"') quoted = false;
      else cell += ch;
    } else if (ch === '"') quoted = true;
    else if (ch === ",") {
      out.push(cell);
      cell = "";
    } else if (ch === "\n" || ch === "\r") break;
    else cell += ch;
  }
  out.push(cell);
  return out[0] === "" && out.length === 1 ? [] : out.map((v, i) => (i === 0 ? v.replace(/^﻿/, "") : v));
}

type Draft = {
  device_kind: DeviceLogDeclaration["device_kind"];
  time_column: string;
  record_id_column: string;
  label_column: string;
  time_format: DeviceLogDeclaration["time_format"];
  resolution_s: string;
  rounding: DeviceLogDeclaration["rounding"];
  file_id: string;
};
const EMPTY: Draft = {
  device_kind: "other_device_log",
  time_column: "",
  record_id_column: "",
  label_column: "",
  time_format: "iso_local",
  resolution_s: "1",
  rounding: "nearest",
  file_id: "",
};

const COLS: Column<DeviceLogOut>[] = [
  { id: "ex", header: "Exhibit", cell: (l) => <span className={x.mono}>{l.file_id}</span>, sortValue: (l) => l.file_id, width: "76px" },
  { id: "file", header: "File", cell: (l) => l.filename, sortValue: (l) => l.filename },
  { id: "kind", header: "Device", cell: (l) => KIND[l.declaration.device_kind] ?? l.declaration.device_kind, width: "150px" },
  { id: "col", header: "Time column", cell: (l) => <span className={x.mono}>{l.declaration.time_column}</span>, width: "110px" },
  {
    id: "fmt",
    header: "Written as",
    cell: (l) => `${FORMAT[l.declaration.time_format] ?? l.declaration.time_format}, ${l.declaration.resolution_s} s ${ROUNDING[l.declaration.rounding] ?? l.declaration.rounding}`,
    width: "22%",
  },
  { id: "n", header: "Records", cell: (l) => l.n_records, sortValue: (l) => l.n_records, align: "end", width: "80px" },
  { id: "bad", header: "No readable time", cell: (l) => l.n_time_unreadable + l.n_time_absent, align: "end", width: "128px" },
  { id: "sha", header: "SHA-256", cell: (l) => <span title={l.sha256}>{l.sha256.slice(0, 12)}</span>, mono: true, width: "116px" },
];

export function DeviceLogs({ caseId, logs, onAdded }: { caseId: string; logs: DeviceLogOut[]; onAdded: (log: DeviceLogOut) => Promise<void> | void }) {
  const [file, setFile] = useState<File | null>(null);
  const [columns, setColumns] = useState<string[]>([]);
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const [inputKey, setInputKey] = useState(0);
  const set = (change: Partial<Draft>) => setDraft((d) => ({ ...d, ...change }));

  const choose = async (f: File | null) => {
    setFile(f);
    setError(null);
    setAdded(null);
    setDraft(EMPTY);
    setColumns([]);
    if (!f) return;
    try {
      const cols = headerColumns(await f.slice(0, 65536).text());
      setColumns(cols);
      if (!cols.length) setError("The file has no header row.");
    } catch {
      setError("The file could not be read.");
    }
  };

  const submit = async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const declaration: DeviceLogDeclaration = {
        device_kind: draft.device_kind,
        time_column: draft.time_column,
        record_id_column: draft.record_id_column || null,
        label_column: draft.label_column || null,
        time_format: draft.time_format,
        resolution_s: Number(draft.resolution_s),
        rounding: draft.rounding,
      };
      const log = await api.addDeviceLog(caseId, file, declaration, draft.file_id.trim() || undefined);
      setAdded(`${log.file_id} added: ${log.n_records} records, ${log.n_time_unreadable + log.n_time_absent} without a readable time.`);
      setFile(null);
      setInputKey((k) => k + 1);
      setColumns([]);
      setDraft(EMPTY);
      await onAdded(log);
    } catch (err) {
      setError(errorText(err, "The device log could not be added."));
    } finally {
      setBusy(false);
    }
  };

  const ready = !!file && !!draft.time_column && Number(draft.resolution_s) > 0;
  const columnSelect = (label: string, key: "time_column" | "record_id_column" | "label_column", optional: boolean) => (
    <Field label={label}>
      <select value={draft[key]} onChange={(e) => set({ [key]: e.target.value })} required={!optional}>
        <option value="">{optional ? "none" : "choose"}</option>
        {columns.map((col, i) => (
          <option key={`${i}-${col}`} value={col}>
            {col}
          </option>
        ))}
      </select>
    </Field>
  );

  return (
    <Panel
      title="Device logs"
      titleId="clk-logs-h"
      meta={`${logs.length}`}
      flush
      data-testid="device-logs"
      help={
        <HelpTip title="Device logs">
          CSV logs of devices with their own clocks (cameras, door controllers). You declare how each is read; the bytes are kept unchanged and no time
          is converted. Only the header row is read in the browser, to offer its column names.
        </HelpTip>
      }
    >
      {logs.length > 0 ? (
        <DataTable caption="Device logs" hideCaption columns={COLS} rows={logs} rowKey={(l) => l.file_id} />
      ) : (
        <p className={x.pad}>No device logs in this case.</p>
      )}
      <div className={c.formBox}>
        <DeclForm
          label="Add a device log"
          onSubmit={() => void submit()}
          note={file && columns.length > 0 ? "The declaration is kept with the log; the file is stored byte for byte." : undefined}
          actions={
            <>
              <Button type="submit" variant={ready ? "primary" : "secondary"} icon="plus" disabled={busy || !ready}>
                {busy ? "Adding…" : "Add device log"}
              </Button>
            </>
          }
        >
          <FieldGroup legend="Add a device log">
            <Field label="Device log (.csv)" wide>
              <input key={inputKey} type="file" accept=".csv,text/csv" onChange={(e) => void choose(e.target.files?.[0] ?? null)} />
            </Field>
            {file && columns.length > 0 && (
              <>
                <Field label="Device kind">
                  <select value={draft.device_kind} onChange={(e) => set({ device_kind: e.target.value as Draft["device_kind"] })}>
                    {Object.entries(KIND).map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </select>
                </Field>
                {columnSelect("Time column", "time_column", false)}
                {columnSelect("Record id column", "record_id_column", true)}
                {columnSelect("Event column", "label_column", true)}
                <Field label="Time written as">
                  <select value={draft.time_format} onChange={(e) => set({ time_format: e.target.value as Draft["time_format"] })}>
                    {Object.entries(FORMAT).map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Resolution (s)">
                  <input type="number" min="0" step="any" value={draft.resolution_s} onChange={(e) => set({ resolution_s: e.target.value })} />
                </Field>
                <Field label="Rounding">
                  <select value={draft.rounding} onChange={(e) => set({ rounding: e.target.value as Draft["rounding"] })}>
                    <option value="nearest">nearest</option>
                    <option value="floor">truncated (floor)</option>
                  </select>
                </Field>
                <Field label="Exhibit label" hint="Blank: the next free label">
                  <input placeholder="next free" value={draft.file_id} maxLength={5} onChange={(e) => set({ file_id: e.target.value })} />
                </Field>
              </>
            )}
          </FieldGroup>
        </DeclForm>
        <ErrorLine>{error}</ErrorLine>
        {added && <Note>{added}</Note>}
      </div>
    </Panel>
  );
}
