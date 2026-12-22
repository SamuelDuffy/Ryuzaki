"use client";

// Gap 10 (experimental): the tower and BSSID reference lookup under the Locations map. The
// examiner names a record exhibit and the column(s) holding a cell key (site and sector) or a
// BSSID; the local API reads each record's key and returns the reference records for it with an
// explicit state (known, conflicting, stale, absent, key missing, key invalid). The reference is
// one offline file on this computer, named with its revision and snapshot date on every result.
// A reference area is where the REFERENCE places a tower or access point within its stated
// precision: the map draws it as a dashed area, never as a point and never as a device position.
// Picking a row selects the input record (the detail pane opens it); "Replay" reads the
// reference record again from the installed file and shows its line as written.
import { useEffect, useMemo, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactParam, type ArtifactRef } from "@/lib/api/artifacts";
import {
  radioReferenceApi,
  type CaseRadioLookup,
  type LookupDeclaration,
  type LookupRow,
  type ReferenceRecord,
  type ReferenceRecordReplay,
  type ReferenceStatus,
} from "@/lib/api/radioReference";
import { ExperimentalNotice } from "@/components/ui";
import { StatusLabel } from "@/components/ui/primitives";
import e from "./evidence.module.css";
import l from "./locations.module.css";
import mo from "./modules.module.css";
import s from "./sectors.module.css";

export const REFERENCE_GATE = "Read against a synthetic reference only; no licensed reference has been imported and checked against surveyed locations.";

export const STATE: Record<LookupRow["state"], string> = {
  known: "known",
  conflicting: "conflicting records",
  stale: "stale",
  absent: "not in the reference",
  key_missing: "no key in the record",
  key_invalid: "not a valid key",
};
const STATE_LONG: Record<LookupRow["state"], string> = {
  known: "The reference has this key and every record for it states the same location and precision.",
  conflicting: "Records for this key state other locations or another precision. All of them are listed; none is chosen.",
  stale: "The reference has one location for this key, but every record for it is out of date.",
  absent: "The reference has no record for this key. The reference may be partial: this is not evidence that the transmitter did not exist.",
  key_missing: "The record has no value in the key column(s).",
  key_invalid: "The value is not a key of this type.",
};
const STALE: Record<string, string> = {
  not_seen_within_window_of_snapshot: "not seen within the window before the reference snapshot",
  event_before_first_seen: "record time is before the reference first saw it",
  event_after_last_seen: "record time is long after the reference last saw it",
};
const EVENT_TIME: Record<LookupRow["event_time_status"], string> = {
  compared: "compared with the observed dates",
  time_absent: "no record time: observed dates not compared",
  time_unreadable: "record time unreadable: observed dates not compared",
  time_not_wall_clock: "record time is a counter: observed dates not compared",
  time_zone_undeclared: "no time zone declared: observed dates not compared",
  local_time_nonexistent: "local time does not exist (clocks skipped it): observed dates not compared",
};
const CONVERSION: Record<string, string> = {
  bssid_lowercased: "lower-cased",
  bssid_separators_normalised: "separators read as colons",
  bssid_dotted_groups: "dotted groups read as colons",
};

/** A reference record drawn on the map: an area of the stated radius, never a point. */
export type ReferenceArea = { id: string; key: string; lat: number; lon: number; radiusM: number; on: boolean; conflicting: boolean };

export function referenceAreas(data: CaseRadioLookup | null, selectedKey: string | null): ReferenceArea[] {
  if (!data) return [];
  const p = data.result.payload;
  const on = new Set<number>();
  const conflicting = new Set<number>();
  for (const r of p.rows) {
    for (const k of r.links) {
      if (artifactParam(r.ref) === selectedKey) on.add(k.record_index);
      if (r.state === "conflicting") conflicting.add(k.record_index);
    }
  }
  return p.records.flatMap((rec, i) =>
    rec.precision_status === "stated" && rec.precision_m
      ? [{ id: rec.record_id, key: rec.key, lat: rec.lat, lon: rec.lon, radiusM: rec.precision_m, on: on.has(i), conflicting: conflicting.has(i) }]
      : [],
  );
}

type Form = { cellFile: string; site: string; sector: string; cellZone: string; bssidFile: string; bssid: string; bssidZone: string };
const BLANK: Form = { cellFile: "", site: "", sector: "", cellZone: "", bssidFile: "", bssid: "", bssidZone: "" };
const opt = (x: string) => (x.trim() ? x.trim() : null);

function declarations(f: Form): LookupDeclaration[] {
  const out: LookupDeclaration[] = [];
  if (f.cellFile && f.site.trim())
    out.push({ file_id: f.cellFile, key_type: "cell", key_columns: f.sector.trim() ? [f.site.trim(), f.sector.trim()] : [f.site.trim()], time_zone: opt(f.cellZone) });
  if (f.bssidFile && f.bssid.trim()) out.push({ file_id: f.bssidFile, key_type: "bssid", key_columns: [f.bssid.trim()], time_zone: opt(f.bssidZone) });
  return out;
}

function precision(r: ReferenceRecord): string {
  return r.precision_status === "stated" && r.precision_m ? `± ${r.precision_m.toLocaleString("en-GB")} m` : "precision not stated: not drawn";
}

function ReferenceFacts({ status }: { status: ReferenceStatus | null }) {
  if (!status) return <p className={s.note}>Reading which reference is installed…</p>;
  if (status.status !== "available" || !status.reference)
    return (
      <p className={e.warn} role="alert" data-testid="reference-unavailable">
        No usable offline reference is installed ({status.reason ?? "unknown"}
        {status.rejected_lines.length ? `, rejected lines ${status.rejected_lines.join(", ")}` : ""}). Lookups are off.
      </p>
    );
  const p = status.reference;
  return (
    <p className={s.facts} data-testid="reference-provenance">
      Reference <b>{p.reference_id}</b>, revision <b>{p.revision}</b>, snapshot {p.snapshot_date}, datum {p.datum}, {p.n_cell} cell and {p.n_bssid} BSSID records;
      stale after {p.stale_after_days} days. {p.synthetic ? "Synthetic test data: not real tower or access point locations." : `Licence: ${p.licence}.`} Data
      SHA-256 <span className={s.mono}>{p.data_sha256.slice(0, 12)}…</span>
    </p>
  );
}

export function ReferenceLookup({
  caseId,
  snapshotId,
  recordExhibits,
  selectedKey,
  data,
  onData,
  onPick,
}: {
  caseId: string;
  snapshotId: string;
  /** The case's record exhibits (file id and name) that keys can be read from. */
  recordExhibits: { file_id: string; label: string }[];
  selectedKey: string | null;
  data: CaseRadioLookup | null;
  onData: (d: CaseRadioLookup | null) => void;
  onPick: (ref: ArtifactRef) => void;
}) {
  const [status, setStatus] = useState<ReferenceStatus | null>(null);
  const [form, setForm] = useState<Form>(BLANK);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [replay, setReplay] = useState<{ line: number; out: ReferenceRecordReplay | null; error: string | null } | null>(null);
  const set = (k: keyof Form) => (x: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: x.target.value }));

  useEffect(() => {
    let live = true;
    radioReferenceApi
      .status()
      .then((x) => live && setStatus(x))
      .catch(() => live && setStatus({ status: "unavailable", reason: "status_unreadable", rejected_lines: [] }));
    return () => {
      live = false;
    };
  }, []);

  const decls = declarations(form);
  const available = status?.status === "available";
  const run = async () => {
    setBusy(true);
    setError(null);
    setReplay(null);
    try {
      onData(await radioReferenceApi.lookup(caseId, { snapshot_id: snapshotId, reference_revision: status?.reference?.revision ?? null, sources: decls }));
    } catch (err) {
      onData(null);
      setError(
        err instanceof ApiError && err.code === "reference_changed"
          ? "The installed reference changed since this page read it. Reload to see the new revision."
          : errorText(err, "The reference lookup could not be run."),
      );
    } finally {
      setBusy(false);
    }
  };
  const doReplay = async (line: number) => {
    const p = data?.result.payload.reference;
    if (!p) return;
    setReplay({ line, out: null, error: null });
    try {
      setReplay({ line, out: await radioReferenceApi.replay(line, p), error: null });
    } catch (err) {
      setReplay({ line, out: null, error: errorText(err, "The reference record could not be replayed.") });
    }
  };

  const payload = data?.result.payload ?? null;
  const counts = useMemo(() => {
    const c = new Map<string, number>();
    for (const r of payload?.rows ?? []) c.set(r.state, (c.get(r.state) ?? 0) + 1);
    return c;
  }, [payload]);

  return (
    <section className={l.lookup} aria-labelledby="ref-h" data-testid="reference-lookup">
      <div className={mo.evHead}>
        <h3 id="ref-h">Tower and BSSID reference</h3>
        <StatusLabel status="experimental" />
      </div>
      <ExperimentalNotice gate={REFERENCE_GATE} />
      <p className={s.note} data-testid="reference-statement">
        Looks up the cell or BSSID each record names in one offline reference on this computer. A reference area is where the reference places a tower or
        access point, within its stated precision. It is not where any device was, and it does not attribute any record to a person. Nothing is fetched online.
      </p>
      <ReferenceFacts status={status} />
      {recordExhibits.length === 0 ? (
        <p className={s.note}>Add a record exhibit (carrier records or a Wi-Fi scan log) to look up its keys.</p>
      ) : (
        <form
          className={`${s.form} ${l.lookupForm}`}
          aria-label="Reference lookup settings"
          onSubmit={(x) => {
            x.preventDefault();
            void run();
          }}
        >
          <fieldset>
            <legend>Cell keys (site and sector)</legend>
            <label className={s.field}>
              Records
              <select value={form.cellFile} onChange={set("cellFile")} aria-label="Cell records exhibit">
                <option value="">none</option>
                {recordExhibits.map((x) => (
                  <option key={x.file_id} value={x.file_id}>
                    {x.file_id} ({x.label})
                  </option>
                ))}
              </select>
            </label>
            <label className={s.field}>
              Site column
              <input value={form.site} onChange={set("site")} placeholder="or one column written site/sector" />
            </label>
            <label className={s.field}>
              Sector column
              <input value={form.sector} onChange={set("sector")} placeholder="empty when the site column holds both" />
            </label>
            <label className={s.field}>
              Record time zone
              <input value={form.cellZone} onChange={set("cellZone")} placeholder="Europe/London, UTC or +01:00" />
            </label>
          </fieldset>
          <fieldset>
            <legend>BSSID keys</legend>
            <label className={s.field}>
              Records
              <select value={form.bssidFile} onChange={set("bssidFile")} aria-label="BSSID records exhibit">
                <option value="">none</option>
                {recordExhibits.map((x) => (
                  <option key={x.file_id} value={x.file_id}>
                    {x.file_id} ({x.label})
                  </option>
                ))}
              </select>
            </label>
            <label className={s.field}>
              BSSID column
              <input value={form.bssid} onChange={set("bssid")} />
            </label>
            <label className={s.field}>
              Record time zone
              <input value={form.bssidZone} onChange={set("bssidZone")} placeholder="America/New_York, UTC or -05:00" />
            </label>
          </fieldset>
          <div className={s.actions}>
            <button type="submit" className={e.action} disabled={busy || !available || decls.length === 0}>
              {busy ? "Looking up…" : "Look up"}
            </button>
            <span className={s.note}>Without a time zone the record times are not compared with the reference’s observed dates.</span>
          </div>
        </form>
      )}
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {data && payload && (
        <>
          <p className={s.facts} data-testid="reference-counts">
            Looked up {payload.rows.length} records against {payload.reference.reference_id} revision {payload.reference.revision}:{" "}
            {(Object.keys(STATE) as LookupRow["state"][]).map((k, i) => `${i ? ", " : ""}${counts.get(k) ?? 0} ${STATE[k]}`).join("")}.
          </p>
          <LookupTable data={data} selectedKey={selectedKey} onPick={onPick} onReplay={(line) => void doReplay(line)} />
        </>
      )}
      {replay && (
        <div className={l.replay} data-testid="reference-replay" role="status">
          {replay.error && <span className={e.warn}>{replay.error}</span>}
          {!replay.out && !replay.error && <span>Replaying line {replay.line}…</span>}
          {replay.out && (
            <>
              <span>
                Reference record <b>{replay.out.record.record_id}</b>, line {replay.out.record.line} of {replay.out.reference.reference_id} revision{" "}
                {replay.out.reference.revision} (snapshot {replay.out.reference.snapshot_date}), verified against data SHA-256{" "}
                <span className={s.mono}>{replay.out.reference.data_sha256.slice(0, 12)}…</span>
              </span>
              <code className={l.line} data-testid="reference-replay-line">
                {replay.out.written}
              </code>
            </>
          )}
        </div>
      )}
    </section>
  );
}

function LookupTable({
  data,
  selectedKey,
  onPick,
  onReplay,
}: {
  data: CaseRadioLookup;
  selectedKey: string | null;
  onPick: (ref: ArtifactRef) => void;
  onReplay: (line: number) => void;
}) {
  const p = data.result.payload;
  return (
    <div className={l.scroll}>
      <table className={l.table} aria-label="Reference lookups">
        <thead>
          <tr>
            <th scope="col">Record</th>
            <th scope="col">Key as written</th>
            <th scope="col">State</th>
            <th scope="col">Reference records</th>
          </tr>
        </thead>
        <tbody>
          {p.rows.map((r) => {
            const k = artifactParam(r.ref);
            const loc = r.ref.locator;
            const id = loc.kind === "record" ? (loc.native_record_id ?? `line ${loc.source_line ?? loc.record_index + 1}`) : "";
            return (
              <tr
                key={`${r.source}:${k}`}
                className={l.row}
                aria-selected={k === selectedKey}
                tabIndex={0}
                data-lookup-row={id}
                data-state={r.state}
                onClick={() => onPick(r.ref)}
                onKeyDown={(x) => {
                  if (x.key === "Enter" || x.key === " ") {
                    x.preventDefault();
                    onPick(r.ref);
                  }
                }}
              >
                <td className={l.item}>
                  <span className={s.mono}>{r.ref.file_id}</span> <span className={mo.small}>{id}</span>
                  {loc.kind === "record" && loc.source_line && <div className={mo.small}>line {loc.source_line}</div>}
                </td>
                <td>
                  <span className={s.mono}>{r.key_written ?? "–"}</span>
                  <div className={mo.small}>
                    {r.key_type === "cell" ? "cell" : "BSSID"}
                    {r.key && r.key !== r.key_written ? ` · compared as ${r.key}` : ""}
                    {r.conversions.length ? ` · ${r.conversions.map((c) => CONVERSION[c] ?? c).join(", ")}` : ""}
                  </div>
                </td>
                <td title={STATE_LONG[r.state]}>
                  {STATE[r.state]}
                  <div className={mo.small}>{EVENT_TIME[r.event_time_status]}</div>
                </td>
                <td>
                  {r.links.length === 0 && "–"}
                  {r.links.map((link) => {
                    const rec = p.records[link.record_index];
                    if (!rec) return null;
                    return (
                      <div key={link.record_index} className={l.refRec} data-ref-record={rec.record_id}>
                        <span className={s.mono}>{rec.record_id}</span> {rec.lat_written}, {rec.lon_written} · {precision(rec)}
                        <div className={mo.small}>
                          seen {rec.first_seen} to {rec.last_seen} · {rec.source}
                          {link.stale_reasons.length ? ` · ${link.stale_reasons.map((x) => STALE[x] ?? x).join("; ")}` : ""}
                        </div>
                        <button
                          type="button"
                          className={l.replayBtn}
                          onClick={(x) => {
                            x.stopPropagation();
                            onReplay(rec.line);
                          }}
                        >
                          Replay line {rec.line}
                        </button>
                      </div>
                    );
                  })}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
