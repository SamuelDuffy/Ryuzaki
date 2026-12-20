"use client";

// Analysis > Clock reconciliation (BT01 and follow-ups, experimental): device-log clocks placed on
// one reference clock. The examiner adds the device logs (declaring how each is read), declares
// every anchor (rows of one shared event, named by hand), every reset, the rows to place and the
// model (offset only, or a linear drift within a declared bound); nothing is matched or detected
// automatically. Results show intervals on the reference clock, the anchors each used, each
// clock's drift (withheld when the anchors are insufficient), ambiguous order where feasible
// clocks disagree, and drill down to the source row in the inspector. Declarations can be saved
// per device as numbered versions; the Timeline lane draws them only under the chosen policy.
//
// The Analysis module view hands its lane to the Timeline through lib/clockLane.ts (in memory,
// this page only): the Timeline draws it, experimental and never counted, under the policy chosen
// here ("Timeline lane").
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
import { publishClockLane, type ClockLane } from "@/lib/clockLane";
import { useWorkspace } from "@/components/cases/workspace";
import { Button, DataTable, Facts, HelpTip, Inspector, InspectorSection, Panel, type Column } from "@/components/ui";
import { DeclForm, ErrorLine, ExamPage, Field, FieldGroup, ModuleNotice, Tally, examClass as x } from "../examine/ExamParts";
import { ClockDeclarations, type LanePolicy } from "./ClockDeclarations";
import { ClockResults, keyOf } from "./ClockResults";
import { DeviceLogs } from "./DeviceLogs";
import c from "./clocks.module.css";

type RowDecl = { anchor: string; place: boolean; reset: boolean };
type Model = "offset" | "drift";
const NO_DECL: RowDecl = { anchor: "", place: false, reset: false };

/** `onResult` (RP11, inside the Timeline): what the Timeline's experimental lane draws under the
 *  chosen policy (this visit's fit, or saved declarations), or null when it is off or failed. */
export function ClocksPanel({ onResult }: { onResult?: (lane: ClockLane | null) => void } = {}) {
  const w = useWorkspace();
  const { caseData, epoch, refresh } = w;
  const caseId = caseData.case_id;
  const tz = w.loc.scope.tz;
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
  const [saved, setSaved] = useState<SavedClockDeclaration[]>([]);
  const [declared, setDeclared] = useState<CaseDeclaredClocksResponse | null>(null);
  const [policy, setPolicy] = useState<LanePolicy>("visit");
  const [device, setDevice] = useState("");
  const [saveError, setSaveError] = useState<string | null>(null);
  // The source row in the inspector: URL key ck (exhibit:row), so reload and Back keep it.
  const drill = w.loc.params.ck ?? null;
  const setDrill = (k: string | null) => w.go({ merge: { ck: k ?? "" } });
  // Outside the Timeline the saved declarations are always read, to say how each would be used.
  const readSaved = !onResult || policy === "latest_saved";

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

  useEffect(() => {
    if (!readSaved) {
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
  }, [caseId, readSaved, saved, epoch]);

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
  const rowDecl = (k: string): RowDecl => decl[k] ?? NO_DECL;
  const setRow = (k: string, change: Partial<RowDecl>) => setDecl((d) => ({ ...d, [k]: { ...(d[k] ?? NO_DECL), ...change } }));

  const anchors = useMemo(() => {
    const out = new Map<string, DeviceRecord[]>();
    for (const [k, d] of Object.entries(decl)) {
      const id = d.anchor.trim();
      const r = byKey.get(k);
      if (id && r) out.set(id, [...(out.get(id) ?? []), r]);
    }
    return [...out.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [decl, byKey]);
  const picked = (f: keyof RowDecl) =>
    Object.entries(decl)
      .filter(([, d]) => d[f])
      .map(([k]) => byKey.get(k))
      .filter((r): r is DeviceRecord => !!r);
  const targets = picked("place");
  const resets = picked("reset");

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
          records: recs.map((r) => r.ref),
        })),
      resets: resets.filter(on).map((r) => ({ file_id: r.ref.file_id, first_source_row: r.ref.source_row })),
      targets: targets.filter(on).map((r) => r.ref),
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
    const at = (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => (next[keyOf(r)] ??= { ...NO_DECL });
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
    await refresh(); // the first log may give the case its first exhibit
    setReload((n) => n + 1);
  }, [refresh]);

  const drilled = drill ? byKey.get(drill) : undefined;
  const recName = (r: Pick<DeviceRecordRef, "file_id" | "source_row">) => {
    const rec = byKey.get(keyOf(r));
    return `${r.file_id} row ${r.source_row}${rec?.label ? ` · ${rec.label}` : ""}`;
  };

  const recordCols: Column<DeviceRecord>[] = [
    { id: "ex", header: "Exhibit", cell: (r) => r.ref.file_id, mono: true, width: "70px" },
    { id: "row", header: "Row", cell: (r) => r.ref.source_row, align: "end", width: "56px" },
    { id: "id", header: "Record id", cell: (r) => r.ref.native_record_id ?? "–", mono: true, width: "104px" },
    { id: "ev", header: "Event", cell: (r) => r.label ?? "–" },
    {
      id: "native",
      header: "Native time as written",
      cell: (r) => (
        <>
          <span className={x.mono}>{r.ref.native_time || "(empty)"}</span>
          {r.native_time_status !== "read" && <span className={x.sub}>{r.native_time_status}</span>}
        </>
      ),
      width: "200px",
    },
    {
      id: "anchor",
      header: "Anchor",
      cell: (r) => {
        const k = keyOf(r.ref);
        return (
          <input
            className={x.cellInput}
            aria-label={`Anchor for ${r.ref.file_id} row ${r.ref.source_row}`}
            value={rowDecl(k).anchor}
            maxLength={40}
            onChange={(e) => setRow(k, { anchor: e.target.value })}
          />
        );
      },
      width: "120px",
    },
    {
      id: "place",
      header: "Place",
      cell: (r) => {
        const k = keyOf(r.ref);
        return (
          <input
            type="checkbox"
            className={x.cellCheck}
            aria-label={`Place ${r.ref.file_id} row ${r.ref.source_row}`}
            checked={rowDecl(k).place}
            onChange={(e) => setRow(k, { place: e.target.checked })}
          />
        );
      },
      width: "64px",
    },
    {
      id: "reset",
      header: "Reset starts",
      cell: (r) => {
        const k = keyOf(r.ref);
        return (
          <input
            type="checkbox"
            className={x.cellCheck}
            aria-label={`Reset starts at ${r.ref.file_id} row ${r.ref.source_row}`}
            checked={rowDecl(k).reset}
            onChange={(e) => setRow(k, { reset: e.target.checked })}
          />
        );
      },
      width: "100px",
    },
  ];
  const anchorCols: Column<[string, DeviceRecord[]]>[] = [
    { id: "id", header: "Anchor", cell: ([id]) => id, mono: true, width: "110px" },
    { id: "recs", header: "Records", cell: ([, recs]) => recs.map((r) => recName(r.ref)).join("; ") },
    {
      id: "use",
      header: "Use",
      cell: ([id]) => (
        <select
          className={x.cellInput}
          aria-label={`Use of anchor ${id}`}
          value={heldOut.has(id) ? "held_out" : "fit"}
          onChange={(e) =>
            setHeldOut((s) => {
              const n = new Set(s);
              if (e.target.value === "held_out") n.add(id);
              else n.delete(id);
              return n;
            })
          }
        >
          <option value="fit">Fit</option>
          <option value="held_out">Held out (check only)</option>
        </select>
      ),
      width: "200px",
    },
  ];

  return (
    <ExamPage testId="clocks">
      <ModuleNotice id="clocks">
        <span data-testid="clocks-note">
          The reference clock is read as written and is not verified to UTC. Nothing is matched or detected automatically. The model is offset only
          unless you allow a linear drift within a bound you declare, and bounds depend on the uncertainty you declare.
        </span>
      </ModuleNotice>
      <ErrorLine>{loadError}</ErrorLine>
      {page && <DeviceLogs caseId={caseId} logs={logs} onAdded={added} />}
      {page && logs.length > 0 && (
        <>
          <Panel
            title="Setup"
            titleId="clk-setup-h"
            help={
              <HelpTip title="Setup">
                Choose the reference clock and the model. Then, in the device records below, give rows of one shared event the same anchor name
                (exactly one on the reference clock), tick the rows to place and the first row after a clock reset. An anchor held out is a check, not a
                fit input.
              </HelpTip>
            }
          >
            <DeclForm
              label="Reconciliation settings"
              onSubmit={() => void run()}
              actions={
                <>
                  <Button type="submit" variant="primary" disabled={busy || !targets.length}>
                    Reconcile
                  </Button>
                  <Tally>
                    {anchors.length} anchor{anchors.length === 1 ? "" : "s"} · {targets.length} to place · {resets.length} reset{resets.length === 1 ? "" : "s"}
                  </Tally>
                </>
              }
            >
              <FieldGroup>
                <Field label="Reference clock">
                  <select value={reference} onChange={(e) => setReference(e.target.value)}>
                    {logs.map((l) => (
                      <option key={l.file_id} value={l.file_id}>
                        {l.file_id} {l.filename}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field label="Clock model">
                  <select value={model} onChange={(e) => setModel(e.target.value as Model)}>
                    <option value="offset">Offset only</option>
                    <option value="drift">Offset and linear drift</option>
                  </select>
                </Field>
                {model === "drift" && (
                  <Field label="Drift bound (ppm)">
                    <input type="number" min="0" max="10000" step="any" value={driftPpm} onChange={(e) => setDriftPpm(e.target.value)} />
                  </Field>
                )}
                <Field label="Minimum anchor span (s)">
                  <input type="number" min="0" step="any" value={minSpan} onChange={(e) => setMinSpan(e.target.value)} />
                </Field>
                <Field label="Anchor uncertainty (seconds)">
                  <input type="number" min="0" step="any" value={uncertainty} onChange={(e) => setUncertainty(e.target.value)} />
                </Field>
              </FieldGroup>
            </DeclForm>
            <ErrorLine>{runError}</ErrorLine>
            {anchors.length > 0 && (
              <div className={c.gapTop}>
                <DataTable caption="Declared anchors" columns={anchorCols} rows={anchors} rowKey={([id]) => id} />
              </div>
            )}
          </Panel>

          <Panel
            title="Device records"
            titleId="clk-records-h"
            meta={`${page.records.length}`}
            flush
            help={
              <HelpTip title="Device records">
                Every row of the device logs, with its native time exactly as written (including unreadable ones). Select a row to see its source in the
                inspector.
              </HelpTip>
            }
          >
            <DataTable
              caption="Device records"
              hideCaption
              columns={recordCols}
              rows={page.records}
              rowKey={(r) => keyOf(r.ref)}
              rowLabel={(r) => `${r.ref.file_id} row ${r.ref.source_row}`}
              rowAttrs={(r) => ({ "data-testid": `clk-row-${keyOf(r.ref)}` })}
              activeKey={drill}
              onActiveChange={(k) => setDrill(k)}
              maxHeight="560px"
            />
          </Panel>

          {result && <ClockResults result={result} recName={recName} onSource={(k) => setDrill(k)} />}

          <ClockDeclarations
            logs={logs.filter((l) => l.file_id !== reference)}
            saved={saved}
            declared={declared}
            policy={policy}
            onPolicy={
              onResult
                ? (p) => {
                    setSaveError(null);
                    setPolicy(p);
                  }
                : undefined
            }
            device={device}
            onDevice={setDevice}
            onSave={() => void save()}
            onLoad={load}
            busy={busy}
            error={saveError}
            tz={tz}
          />

          {drilled && (
            <Inspector title={`${drilled.ref.file_id} row ${drilled.ref.source_row}`} subtitle="Clock reconciliation · source row" onClose={() => setDrill(null)}>
              <InspectorSection title="Source row">
                <div data-testid="clocks-source">
                  <Facts
                    items={[
                      ["Exhibit", <span key="e" data-field="exhibit">{`${drilled.ref.file_id} (${filename(drilled.ref.file_id)})`}</span>],
                      ["Row", <span key="r" data-field="row">{drilled.ref.source_row}</span>],
                      ["Record id", drilled.ref.native_record_id ?? "none"],
                      ["Native time", <span key="t" className={x.mono} data-field="native-time">{drilled.ref.native_time || "(empty)"}</span>],
                      ["Read as", drilled.native_time_status],
                      ["Event", drilled.label ?? "none"],
                      ["SHA-256", <span key="s" className={x.mono} title={drilled.ref.file_sha256}>{drilled.ref.file_sha256}</span>],
                    ]}
                  />
                </div>
              </InspectorSection>
              <InspectorSection title="Declared here">
                <Facts
                  items={[
                    ["Anchor", rowDecl(drill ?? "").anchor || "none"],
                    ["Place", rowDecl(drill ?? "").place ? "yes" : "no"],
                    ["Reset starts", rowDecl(drill ?? "").reset ? "yes" : "no"],
                  ]}
                />
              </InspectorSection>
            </Inspector>
          )}
        </>
      )}
    </ExamPage>
  );
}

/** The Analysis module view; its lane goes to the Timeline (lib/clockLane.ts). */
export default function ClocksView() {
  const id = useWorkspace().caseData.case_id;
  const onResult = useCallback((lane: ClockLane | null) => publishClockLane(id, lane), [id]);
  return <ClocksPanel onResult={onResult} />;
}
