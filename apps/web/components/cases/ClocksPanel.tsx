"use client";

// BT01 (experimental): device-log clocks placed on one reference clock. The examiner adds the
// device logs (declaring how each is read), declares every anchor (rows of one shared event,
// picked by hand), every reset, the rows to place and the model (offset only, or a linear drift
// within a declared bound); nothing is matched or detected automatically. Results show
// intervals on the reference clock, the anchors each one used, each clock's drift estimate
// (withheld when the anchors are insufficient), ambiguous order where feasible clocks
// disagree, and drilldown to the source rows. Declarations can be saved per device as numbered
// versions; the Timeline draws them only when the examiner picks that policy.
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type {
  CaseClockFitResponse,
  CaseDeclaredClocksResponse,
  ClockDeclarationBody,
  DeviceRecord,
  DeviceRecordRef,
  DeviceRecordsPage,
  SavedClockDeclaration,
} from "@/lib/api/types";
import { ClockDeclarations, type LanePolicy } from "./ClockDeclarations";
import { DeviceLogs } from "./DeviceLogs";
import type { ClockLane } from "./TimelineMixed";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { ModuleHead } from "./ModuleParts";
import { useWorkspace } from "./workspace";

type RowDecl = { anchor: string; place: boolean; reset: boolean };
type Model = "offset" | "drift";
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
const DRIFT_REASON: Record<string, string> = {
  too_few_anchors: "fewer than two fit anchors",
  anchor_span_too_short: "anchors closer than the minimum span",
  inconsistent_anchors: "anchors contradict each other",
  ambiguous_anchors: "ambiguous anchors",
  rate_unconstrained: "anchors leave the rate unconstrained",
  solver_unavailable: "could not be computed",
};

const ppm = (x: number) => `${x >= 0 ? "+" : ""}${x.toFixed(1)}`;
/** A range end to 0.1 ppm, rounded outward so the shown range holds the computed one. */
const ppmOut = (x: number, up: boolean) => ppm((up ? Math.ceil(x * 10 - 1e-9) : Math.floor(x * 10 + 1e-9)) / 10);

/** `onResult` (RP11): what the Timeline's experimental lane draws under the chosen policy (this
 *  visit's fit, or saved declarations), or null when it is off, cleared or failed. */
export function ClocksPanel({ onResult }: { onResult?: (lane: ClockLane | null) => void } = {}) {
  const { caseData, epoch, refresh } = useWorkspace();
  const caseId = caseData.case_id;
  const [page, setPage] = useState<DeviceRecordsPage | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [reference, setReference] = useState("");
  const [model, setModel] = useState<Model>("offset");
  const [driftPpm, setDriftPpm] = useState("100");
  const [minSpan, setMinSpan] = useState("30");
  const [uncertainty, setUncertainty] = useState("0.25");
  const [decl, setDecl] = useState<Record<string, RowDecl>>({});
  const [heldOut, setHeldOut] = useState<Set<string>>(new Set());
  const [result, setResult] = useState<CaseClockFitResponse | null>(null);
  const [runError, setRunError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [drill, setDrill] = useState<string | null>(null);
  const [saved, setSaved] = useState<SavedClockDeclaration[]>([]);
  const [declared, setDeclared] = useState<CaseDeclaredClocksResponse | null>(null);
  const [policy, setPolicy] = useState<LanePolicy>("visit");
  const [device, setDevice] = useState("");
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    api
      .deviceRecords(caseId)
      .then((p) => {
        if (!live) return;
        setPage(p);
        setLoadError(null);
        const ref = p.logs.find((l) => l.declaration.device_kind === "access_control_log") ?? p.logs[0];
        setReference((r) => (r && p.logs.some((l) => l.file_id === r) ? r : (ref?.file_id ?? "")));
      })
      .catch((err: unknown) => live && setLoadError(errorText(err, "The device logs could not be read.")));
    api
      .clockDeclarations(caseId)
      .then((d) => live && setSaved(d.declarations))
      .catch(() => live && setSaved([]));
    return () => {
      live = false;
    };
  }, [caseId, epoch, reload]);

  // The policy decides what the Timeline lane draws; saved declarations are read only under it.
  useEffect(() => {
    if (policy !== "latest_saved") {
      setDeclared(null);
      return;
    }
    let live = true;
    api
      .declaredClocks(caseId)
      .then((d) => live && setDeclared(d))
      .catch((err: unknown) => {
        if (!live) return;
        setDeclared(null);
        setSaveError(errorText(err, "The saved declarations could not be applied."));
      });
    return () => {
      live = false;
    };
  }, [caseId, policy, saved, epoch]);

  useEffect(() => {
    if (!onResult) return;
    if (policy === "visit" && result)
      onResult({
        snapshotId: result.snapshot.snapshot_id,
        policy: "visit",
        fits: [{ source: "this visit's fit", referenceFormat: result.result.payload.reference.time_format, placements: result.result.payload.placements }],
      });
    else if (policy === "latest_saved" && declared)
      onResult({
        snapshotId: declared.snapshot.snapshot_id,
        policy: "latest_saved",
        fits: declared.items.flatMap((i) =>
          i.result
            ? [
                {
                  source: `${i.declaration.device_file_id} declaration v${i.declaration.version}`,
                  referenceFormat: i.result.payload.reference.time_format,
                  placements: i.result.payload.placements,
                },
              ]
            : [],
        ),
      });
    else onResult(null);
  }, [onResult, policy, result, declared]);

  const logs = useMemo(() => page?.logs ?? [], [page]);
  useEffect(() => {
    if (!logs.some((l) => l.file_id === device && l.file_id !== reference)) setDevice(logs.find((l) => l.file_id !== reference)?.file_id ?? "");
  }, [logs, reference, device]);

  const byKey = useMemo(() => new Map((page?.records ?? []).map((r) => [keyOf(r.ref), r])), [page]);
  const filename = (fid: string) => logs.find((l) => l.file_id === fid)?.filename ?? fid;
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

  const settings = (only?: string) => {
    const on = (r: DeviceRecord) => !only || r.ref.file_id === only;
    return {
      reference_file_id: reference,
      model,
      drift_ppm_max: model === "drift" ? Number(driftPpm) : null,
      minimum_span_s: Number(minSpan),
      anchors: anchors
        .filter(([, recs]) => recs.some(on))
        .map(([id, recs]) => ({
          anchor_id: id,
          role: heldOut.has(id) ? ("held_out" as const) : ("fit" as const),
          uncertainty_s: Number(uncertainty),
          records: recs.map((x) => x.ref),
        })),
      resets: resets.filter(on).map((x) => ({ file_id: x.ref.file_id, first_source_row: x.ref.source_row })),
      targets: targets.filter(on).map((x) => x.ref),
    };
  };

  const run = async () => {
    if (!page) return;
    setBusy(true);
    setRunError(null);
    try {
      setResult(await api.fitClocks(caseId, { snapshot_id: page.snapshot.snapshot_id, ...settings() }));
    } catch (err) {
      setResult(null);
      setRunError(errorText(err, "The clocks could not be reconciled."));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (!page || !device) return;
    setSaveError(null);
    const body: ClockDeclarationBody = { device_file_id: device, ...settings(device) };
    if (!body.targets.length) {
      setSaveError(`Tick at least one row of ${device} to place before saving its declaration.`);
      return;
    }
    setBusy(true);
    try {
      await api.saveClockDeclaration(caseId, body, page.snapshot.snapshot_id);
      setSaved((await api.clockDeclarations(caseId)).declarations);
    } catch (err) {
      setSaveError(errorText(err, "The declaration could not be saved."));
    } finally {
      setBusy(false);
    }
  };

  const load = (d: SavedClockDeclaration) => {
    const b = d.body;
    const next: Record<string, RowDecl> = {};
    const at = (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => (next[keyOf(r)] ??= { anchor: "", place: false, reset: false });
    for (const a of b.anchors) for (const r of a.records) at(r).anchor = a.anchor_id;
    for (const t of b.targets) at(t).place = true;
    for (const r of b.resets) at({ file_id: r.file_id, source_row: r.first_source_row }).reset = true;
    setDecl(next);
    setHeldOut(new Set(b.anchors.filter((a) => a.role === "held_out").map((a) => a.anchor_id)));
    setReference(b.reference_file_id);
    setModel(b.model);
    if (b.drift_ppm_max != null) setDriftPpm(String(b.drift_ppm_max));
    setMinSpan(String(b.minimum_span_s));
    if (b.anchors[0]) setUncertainty(String(b.anchors[0].uncertainty_s));
    setDevice(d.device_file_id);
    setResult(null);
  };

  const added = useCallback(async () => {
    await refresh(); // the first log may give the case its first exhibit (the Timeline re-renders)
    setReload((n) => n + 1);
  }, [refresh]);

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
        Nothing is matched or detected automatically. The model is offset only unless you allow a linear drift within a bound you declare, and
        bounds depend on the uncertainty you declare.
      </p>
      {loadError && (
        <p className={e.warn} role="alert">
          {loadError}
        </p>
      )}
      {page && <DeviceLogs caseId={caseId} logs={logs} onAdded={added} />}
      {page && logs.length > 0 && (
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
                {logs.map((l) => (
                  <option key={l.file_id} value={l.file_id}>
                    {l.file_id} {l.filename}
                  </option>
                ))}
              </select>
            </label>
            <label className={m.field}>
              Clock model
              <select value={model} onChange={(x) => setModel(x.target.value as Model)}>
                <option value="offset">Offset only</option>
                <option value="drift">Offset and linear drift</option>
              </select>
            </label>
            {model === "drift" && (
              <label className={m.field}>
                Drift bound (ppm)
                <input className={m.short} type="number" min="0" max="10000" step="any" value={driftPpm} onChange={(x) => setDriftPpm(x.target.value)} />
              </label>
            )}
            <label className={m.field}>
              Minimum anchor span (s)
              <input className={m.short} type="number" min="0" step="any" value={minSpan} onChange={(x) => setMinSpan(x.target.value)} />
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

          <ClockDeclarations
            logs={logs.filter((l) => l.file_id !== reference)}
            saved={saved}
            declared={declared}
            policy={policy}
            onPolicy={(p) => {
              setSaveError(null);
              setPolicy(p);
            }}
            device={device}
            onDevice={setDevice}
            onSave={() => void save()}
            onLoad={load}
            busy={busy}
            error={saveError}
          />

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
  result: CaseClockFitResponse;
  recName: (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => string;
  onSource: (key: string) => void;
}) {
  const payload = result.result.payload;
  const drift = payload.model === "drift";
  return (
    <>
      <p className={m.facts} data-testid="clocks-status">
        <span>Result: {result.result.status}</span>
        <span>Reference: {payload.reference.file_id} as written</span>
        <span>Model: {drift ? `offset and linear drift within ${payload.drift_ppm_max} ppm` : "offset only"}</span>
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
              <th scope="col">{drift ? "Offset at first anchor (s)" : "Offset to reference (s)"}</th>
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
      {payload.drift.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Clock drift">
            <caption className={m.small}>
              Rate of each clock against the reference, in ppm (positive: the device clock runs slow). The estimate is a least-squares line through the
              fit anchors; the range holds every rate the anchors and their uncertainty allow. Withheld when the anchors are insufficient.
            </caption>
            <thead>
              <tr>
                <th scope="col">Exhibit</th>
                <th scope="col" className={m.right}>
                  Segment
                </th>
                <th scope="col">Anchors</th>
                <th scope="col" className={m.right}>
                  Anchor span (s)
                </th>
                <th scope="col">Estimate (ppm)</th>
                <th scope="col">Range the anchors allow (ppm)</th>
              </tr>
            </thead>
            <tbody>
              {payload.drift.map((d) => (
                <tr key={`${d.file_id}:${d.segment}`} data-testid={`drift-${d.file_id}-${d.segment}`}>
                  <td>
                    <span className={v.ex}>{d.file_id}</span>
                  </td>
                  <td className={m.num}>{d.segment}</td>
                  <td className={m.small}>{d.anchor_ids.join(", ") || "–"}</td>
                  <td className={m.num}>{d.anchor_span_s != null ? d.anchor_span_s.toFixed(1) : "–"}</td>
                  {d.status === "estimated" && d.rate_ppm != null && d.rate_ppm_range ? (
                    <>
                      <td className={m.mono}>{ppm(d.rate_ppm)}</td>
                      <td className={m.mono}>
                        {ppmOut(d.rate_ppm_range[0], false)} to {ppmOut(d.rate_ppm_range[1], true)}
                      </td>
                    </>
                  ) : (
                    <td colSpan={2}>Withheld: {DRIFT_REASON[d.reason ?? ""] ?? d.reason}</td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
