"use client";

// BT01 (experimental): device-log clocks placed on one reference clock. The examiner declares
// every anchor (rows of one shared event, picked by hand), every reset and the rows to place;
// nothing is matched or detected automatically. Results show intervals on the reference clock,
// the anchors each one used, ambiguous order where feasible clocks disagree, and drilldown to
// the source rows. Device logs are read only; their native times are shown exactly as written.
import { useEffect, useMemo, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type { CaseClocksResponse, DeviceRecord, DeviceRecordRef, DeviceRecordsPage } from "@/lib/api/types";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { ModuleHead } from "./ModuleParts";
import { useWorkspace } from "./workspace";

type RowDecl = { anchor: string; place: boolean; reset: boolean };
const keyOf = (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => `${r.file_id}:${r.source_row}`;

const STATUS: Record<string, string> = {
  reference: "reference clock",
  bounded: "placed",
  insufficient_anchors: "insufficient anchors",
  inconsistent_anchors: "anchors contradict each other",
  ambiguous_anchors: "ambiguous anchors",
  solver_unavailable: "could not be computed",
  time_unreadable: "time unreadable",
};
const RELATION: Record<string, string> = {
  before: "before",
  after: "after",
  ambiguous: "ambiguous order",
  unavailable: "not placed",
};
const HELD: Record<string, string> = {
  consistent: "consistent",
  inconsistent: "inconsistent",
  unavailable: "not placed",
};

/** `onResult` (RP11): the latest reconciliation, or null when it is cleared or failed, so the
 *  Timeline can draw its intervals in an experimental lane. */
export function ClocksPanel({ onResult }: { onResult?: (r: CaseClocksResponse | null) => void } = {}) {
  const { caseData } = useWorkspace();
  const caseId = caseData.case_id;
  const [page, setPage] = useState<DeviceRecordsPage | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reference, setReference] = useState("");
  const [uncertainty, setUncertainty] = useState("0.25");
  const [decl, setDecl] = useState<Record<string, RowDecl>>({});
  const [heldOut, setHeldOut] = useState<Set<string>>(new Set());
  const [result, setResult] = useState<CaseClocksResponse | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [drill, setDrill] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api
      .deviceRecords(caseId)
      .then((p) => {
        if (!live) return;
        setPage(p);
        const ref = p.logs.find((l) => l.declaration.device_kind === "access_control_log") ?? p.logs[0];
        setReference((r) => r || (ref?.file_id ?? ""));
      })
      .catch((err: unknown) => live && setLoadError(errorText(err, "The device logs could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId]);

  const byKey = useMemo(() => new Map((page?.records ?? []).map((r) => [keyOf(r.ref), r])), [page]);
  const filename = (fid: string) => page?.logs.find((l) => l.file_id === fid)?.filename ?? fid;
  const row = (k: string): RowDecl => decl[k] ?? { anchor: "", place: false, reset: false };
  const setRow = (k: string, change: Partial<RowDecl>) => setDecl((d) => ({ ...d, [k]: { ...row(k), ...change } }));

  const anchors = useMemo(() => {
    const out = new Map<string, DeviceRecord[]>();
    for (const [k, d] of Object.entries(decl)) {
      const id = d.anchor.trim();
      const r = byKey.get(k);
      if (id && r) out.set(id, [...(out.get(id) ?? []), r]);
    }
    return [...out.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [decl, byKey]);
  const targets = Object.entries(decl)
    .filter(([, d]) => d.place)
    .map(([k]) => byKey.get(k))
    .filter((r): r is DeviceRecord => !!r);
  const resets = Object.entries(decl)
    .filter(([, d]) => d.reset)
    .map(([k]) => byKey.get(k))
    .filter((r): r is DeviceRecord => !!r);

  const run = async () => {
    if (!page) return;
    setBusy(true);
    setRunError(null);
    try {
      const r = await api.reconcileClocks(caseId, {
        snapshot_id: page.snapshot.snapshot_id,
        reference_file_id: reference,
        model: "offset",
        anchors: anchors.map(([id, recs]) => ({
          anchor_id: id,
          role: heldOut.has(id) ? "held_out" : "fit",
          uncertainty_s: Number(uncertainty),
          records: recs.map((x) => x.ref),
        })),
        resets: resets.map((x) => ({
          file_id: x.ref.file_id,
          first_source_row: x.ref.source_row,
        })),
        targets: targets.map((x) => x.ref),
      });
      setResult(r);
      onResult?.(r);
    } catch (err) {
      setResult(null);
      onResult?.(null);
      setRunError(errorText(err, "The clocks could not be reconciled."));
    } finally {
      setBusy(false);
    }
  };

  const drilled = drill ? byKey.get(drill) : undefined;
  const recName = (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => {
    const x = byKey.get(keyOf(r));
    return `${r.file_id} row ${r.source_row}${x?.label ? ` · ${x.label}` : ""}`;
  };
  const openRow = (k: string) => {
    setDrill(k);
    requestAnimationFrame(() => document.getElementById(`clk-row-${k}`)?.scrollIntoView({ block: "nearest" }));
  };

  return (
    <section className={m.card} aria-labelledby="clk-h" data-testid="clocks">
      <ModuleHead id="clk-h" title="Clocks" meta={<span className={m.experimental}>Experimental</span>} />
      <p className={m.expNote} data-testid="clocks-note">
        Places device-log records on one reference clock from anchors you declare. The reference clock is read as written and is not verified to UTC.
        Nothing is matched or detected automatically, the model is offset only, and bounds depend on the uncertainty you declare.
      </p>
      {loadError && (
        <p className={e.warn} role="alert">
          {loadError}
        </p>
      )}
      {page && !page.logs.length && <p className={m.muted}>No device logs in this case.</p>}
      {page && page.logs.length > 0 && (
        <>
          <form
            className={m.form}
            aria-label="Reconciliation settings"
            onSubmit={(x) => {
              x.preventDefault();
              void run();
            }}
          >
            <label className={m.field}>
              Reference clock
              <select value={reference} onChange={(x) => setReference(x.target.value)}>
                {page.logs.map((l) => (
                  <option key={l.file_id} value={l.file_id}>
                    {l.file_id} {l.filename}
                  </option>
                ))}
              </select>
            </label>
            <label className={m.field}>
              Anchor uncertainty (seconds)
              <input className={m.short} type="number" min="0" step="any" value={uncertainty} onChange={(x) => setUncertainty(x.target.value)} />
            </label>
            <button type="submit" className={e.action} disabled={busy || !targets.length}>
              Reconcile
            </button>
            <span className={m.small}>
              {anchors.length} anchor{anchors.length === 1 ? "" : "s"} · {targets.length} to place · {resets.length} reset{resets.length === 1 ? "" : "s"}
            </span>
          </form>
          {runError && (
            <p className={e.warn} role="alert">
              {runError}
            </p>
          )}

          {anchors.length > 0 && (
            <div className={m.tableWrap}>
              <table className={m.table} aria-label="Declared anchors">
                <thead>
                  <tr>
                    <th scope="col">Anchor</th>
                    <th scope="col">Records</th>
                    <th scope="col">Use</th>
                  </tr>
                </thead>
                <tbody>
                  {anchors.map(([id, recs]) => (
                    <tr key={id}>
                      <td className={m.mono}>{id}</td>
                      <td className={m.small}>{recs.map((r) => recName(r.ref)).join("; ")}</td>
                      <td>
                        <select
                          aria-label={`Use of anchor ${id}`}
                          value={heldOut.has(id) ? "held_out" : "fit"}
                          onChange={(x) =>
                            setHeldOut((s) => {
                              const n = new Set(s);
                              if (x.target.value === "held_out") n.add(id);
                              else n.delete(id);
                              return n;
                            })
                          }
                        >
                          <option value="fit">Fit</option>
                          <option value="held_out">Held out (check only)</option>
                        </select>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {result && <ClockResults result={result} recName={recName} onSource={openRow} />}

          {drilled && (
            <div className={m.outcome} data-testid="clocks-source">
              <b>Source row</b>
              <p className={m.facts}>
                <span>
                  Exhibit {drilled.ref.file_id} ({filename(drilled.ref.file_id)})
                </span>
                <span>Row {drilled.ref.source_row}</span>
                <span>Record id {drilled.ref.native_record_id ?? "none"}</span>
                <span className={m.mono}>Native time {drilled.ref.native_time || "(empty)"}</span>
                <span>Event {drilled.label ?? "none"}</span>
                <span className={m.mono} title={drilled.ref.file_sha256}>
                  SHA-256 {drilled.ref.file_sha256.slice(0, 12)}
                </span>
              </p>
              <button type="button" className={m.link} onClick={() => setDrill(null)}>
                Close
              </button>
            </div>
          )}

          <div className={m.tableWrap}>
            <table className={m.table} aria-label="Device records">
              <caption className={m.small}>
                Give rows of one shared event the same anchor name (exactly one on the reference clock). Tick rows to place, and the first row after a
                clock reset.
              </caption>
              <thead>
                <tr>
                  <th scope="col">Exhibit</th>
                  <th scope="col" className={m.right}>
                    Row
                  </th>
                  <th scope="col">Record id</th>
                  <th scope="col">Event</th>
                  <th scope="col">Native time as written</th>
                  <th scope="col">Anchor</th>
                  <th scope="col">Place</th>
                  <th scope="col">Reset starts</th>
                </tr>
              </thead>
              <tbody>
                {page.records.map((r) => {
                  const k = keyOf(r.ref);
                  const d = row(k);
                  const name = `${r.ref.file_id} row ${r.ref.source_row}`;
                  return (
                    <tr key={k} id={`clk-row-${k}`} aria-current={drill === k ? "true" : undefined} data-testid={`clk-row-${k}`}>
                      <td>
                        <span className={v.ex}>{r.ref.file_id}</span>
                      </td>
                      <td className={m.num}>{r.ref.source_row}</td>
                      <td className={m.mono}>{r.ref.native_record_id ?? "–"}</td>
                      <td>{r.label ?? "–"}</td>
                      <td className={m.mono}>
                        {r.ref.native_time || "(empty)"}
                        {r.native_time_status !== "read" && <span className={m.small}> · {r.native_time_status}</span>}
                      </td>
                      <td>
                        <input
                          className={m.short}
                          aria-label={`Anchor for ${name}`}
                          value={d.anchor}
                          maxLength={40}
                          onChange={(x) => setRow(k, { anchor: x.target.value })}
                        />
                      </td>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Place ${name}`}
                          checked={d.place}
                          onChange={(x) => setRow(k, { place: x.target.checked })}
                        />
                      </td>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Reset starts at ${name}`}
                          checked={d.reset}
                          onChange={(x) => setRow(k, { reset: x.target.checked })}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}

function ClockResults({
  result,
  recName,
  onSource,
}: {
  result: CaseClocksResponse;
  recName: (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => string;
  onSource: (key: string) => void;
}) {
  const payload = result.result.payload;
  return (
    <>
      <p className={m.facts} data-testid="clocks-status">
        <span>Result: {result.result.status}</span>
        <span>Reference: {payload.reference.file_id} as written</span>
        <span className={m.mono} title={result.result.result_id}>
          {result.result.result_id.slice(0, 12)}
        </span>
      </p>
      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Reconciled records">
          <thead>
            <tr>
              <th scope="col">Record</th>
              <th scope="col">Native time as written</th>
              <th scope="col">Use</th>
              <th scope="col">Status</th>
              <th scope="col">Earliest on reference</th>
              <th scope="col">Latest on reference</th>
              <th scope="col">Anchors used</th>
              <th scope="col">
                <span className={m.srOnly}>Source</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {payload.placements.map((p) => {
              const k = keyOf(p.ref);
              return (
                <tr key={`${p.role}-${k}`}>
                  <td>{recName(p.ref)}</td>
                  <td className={m.mono}>{p.ref.native_time}</td>
                  <td className={m.small}>{p.role === "held_out" ? "held-out check" : "to place"}</td>
                  <td>{STATUS[p.status] ?? p.status}</td>
                  <td className={m.mono}>{p.interval?.lower_text ?? "–"}</td>
                  <td className={m.mono}>{p.interval?.upper_text ?? "–"}</td>
                  <td className={m.small}>
                    {p.anchor_ids.join(", ") || "–"}
                    {p.excluded_anchor_ids.length > 0 && ` (left out: ${p.excluded_anchor_ids.join(", ")})`}
                  </td>
                  <td className={m.right}>
                    <button type="button" className={m.link} onClick={() => onSource(k)}>
                      Source row
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {payload.order.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Order of placed records">
            <caption className={m.small}>An order is stated only when it holds for every clock the anchors allow.</caption>
            <thead>
              <tr>
                <th scope="col">Record</th>
                <th scope="col">Order</th>
                <th scope="col">Record</th>
              </tr>
            </thead>
            <tbody>
              {payload.order.map((o) => (
                <tr key={`${keyOf(o.left)}~${keyOf(o.right)}`}>
                  <td>{recName(o.left)}</td>
                  <td data-relation={o.relation}>{RELATION[o.relation] ?? o.relation}</td>
                  <td>{recName(o.right)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {payload.held_out_checks.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Held-out checks">
            <thead>
              <tr>
                <th scope="col">Anchor</th>
                <th scope="col">Placed record</th>
                <th scope="col">Allowed by its reference record</th>
                <th scope="col">Check</th>
              </tr>
            </thead>
            <tbody>
              {payload.held_out_checks.map((c) => (
                <tr key={`${c.anchor_id}-${keyOf(c.placed)}`}>
                  <td className={m.mono}>{c.anchor_id}</td>
                  <td>{recName(c.placed)}</td>
                  <td className={m.mono}>
                    {c.reference_interval.lower_text} – {c.reference_interval.upper_text}
                  </td>
                  <td>{HELD[c.status] ?? c.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Clock segments">
          <thead>
            <tr>
              <th scope="col">Exhibit</th>
              <th scope="col" className={m.right}>
                Segment
              </th>
              <th scope="col">Rows</th>
              <th scope="col">Status</th>
              <th scope="col">Anchors</th>
              <th scope="col">Offset to reference (s)</th>
            </tr>
          </thead>
          <tbody>
            {payload.segments.map((s) => (
              <tr key={`${s.file_id}:${s.segment}`}>
                <td>
                  <span className={v.ex}>{s.file_id}</span>
                </td>
                <td className={m.num}>{s.segment}</td>
                <td className={m.nowrap}>
                  {s.first_source_row}–{s.last_source_row}
                </td>
                <td>{STATUS[s.status] ?? s.status}</td>
                <td className={m.small}>{s.anchor_ids.join(", ") || "–"}</td>
                <td className={m.mono}>{s.offset_s ? `${s.offset_s[0].toFixed(3)} to ${s.offset_s[1].toFixed(3)}` : "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
