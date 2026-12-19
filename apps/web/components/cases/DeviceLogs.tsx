"use client";

// BT01 (experimental): the case's device logs as a table, and adding one. The examiner says how
// the CSV is read (which header column holds the native time, the record id and the event, how
// the time is written and quantized); the bytes are kept unchanged and nothing is converted.
// Only the header row is read in the browser, to offer its column names.
import { useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type { DeviceLogDeclaration, DeviceLogOut } from "@/lib/api/types";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";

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
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        cell += '"';
        i++;
      } else if (c === '"') quoted = false;
      else cell += c;
    } else if (c === '"') quoted = true;
    else if (c === ",") {
      out.push(cell);
      cell = "";
    } else if (c === "\n" || c === "\r") break;
    else cell += c;
  }
  out.push(cell);
  return out[0] === "" && out.length === 1 ? [] : out.map((x, i) => (i === 0 ? x.replace(/^﻿/, "") : x));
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
    <label className={m.field}>
      {label}
      <select value={draft[key]} onChange={(x) => set({ [key]: x.target.value })} required={!optional}>
        <option value="">{optional ? "none" : "choose"}</option>
        {columns.map((c, i) => (
          <option key={`${i}-${c}`} value={c}>
            {c}
          </option>
        ))}
      </select>
    </label>
  );

  return (
    <div data-testid="device-logs">
      {logs.length > 0 ? (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Device logs">
            <thead>
              <tr>
                <th scope="col">Exhibit</th>
                <th scope="col">File</th>
                <th scope="col">Device</th>
                <th scope="col">Time column</th>
                <th scope="col">Written as</th>
                <th scope="col" className={m.right}>
                  Records
                </th>
                <th scope="col" className={m.right}>
                  No readable time
                </th>
                <th scope="col">SHA-256</th>
              </tr>
            </thead>
            <tbody>
              {logs.map((l) => (
                <tr key={l.file_id}>
                  <td>
                    <span className={v.ex}>{l.file_id}</span>
                  </td>
                  <td>{l.filename}</td>
                  <td>{KIND[l.declaration.device_kind] ?? l.declaration.device_kind}</td>
                  <td className={m.mono}>{l.declaration.time_column}</td>
                  <td className={m.small}>
                    {FORMAT[l.declaration.time_format] ?? l.declaration.time_format}, {l.declaration.resolution_s} s {ROUNDING[l.declaration.rounding] ?? l.declaration.rounding}
                  </td>
                  <td className={m.num}>{l.n_records}</td>
                  <td className={m.num}>{l.n_time_unreadable + l.n_time_absent}</td>
                  <td className={m.mono} title={l.sha256}>
                    {l.sha256.slice(0, 12)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className={m.muted}>No device logs in this case.</p>
      )}

      <form
        className={m.form}
        aria-label="Add a device log"
        onSubmit={(x) => {
          x.preventDefault();
          void submit();
        }}
      >
        <label className={m.field}>
          Device log (.csv)
          <input key={inputKey} type="file" accept=".csv,text/csv" onChange={(x) => void choose(x.target.files?.[0] ?? null)} />
        </label>
        {file && columns.length > 0 && (
          <>
            <label className={m.field}>
              Device kind
              <select value={draft.device_kind} onChange={(x) => set({ device_kind: x.target.value as Draft["device_kind"] })}>
                {Object.entries(KIND).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            {columnSelect("Time column", "time_column", false)}
            {columnSelect("Record id column", "record_id_column", true)}
            {columnSelect("Event column", "label_column", true)}
            <label className={m.field}>
              Time written as
              <select value={draft.time_format} onChange={(x) => set({ time_format: x.target.value as Draft["time_format"] })}>
                {Object.entries(FORMAT).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label className={m.field}>
              Resolution (s)
              <input className={m.short} type="number" min="0" step="any" value={draft.resolution_s} onChange={(x) => set({ resolution_s: x.target.value })} />
            </label>
            <label className={m.field}>
              Rounding
              <select value={draft.rounding} onChange={(x) => set({ rounding: x.target.value as Draft["rounding"] })}>
                <option value="nearest">nearest</option>
                <option value="floor">truncated (floor)</option>
              </select>
            </label>
            <label className={m.field}>
              Exhibit label
              <input className={m.short} placeholder="next free" value={draft.file_id} maxLength={5} onChange={(x) => set({ file_id: x.target.value })} />
            </label>
          </>
        )}
        <button type="submit" className={e.action} disabled={busy || !ready}>
          {busy ? "Adding…" : "Add device log"}
        </button>
      </form>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {added && (
        <p className={m.small} role="status">
          {added}
        </p>
      )}
    </div>
  );
}
