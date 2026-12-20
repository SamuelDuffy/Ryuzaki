"use client";

// Analysis > Fragility (ER03). Each stored run re-ran one supported analysis (BT04 plane
// measurement, experimental; timeline counts, descriptive) under exclusions and parameter changes
// declared before it started. Setup: the declaration form for a new timeline run. Results: one
// panel per run. Inspector: the selected row's driving exhibit, opening in Evidence. Descriptive
// derived measurements: a change beyond tolerance is never a conclusion.
import { useCallback, useEffect, useState } from "react";
import { expectKeys } from "@/lib/api/shape";
import { errorText } from "@/lib/api/client";
import { fragilityApi, type FragilityRun, type FragilityRunOut, type FragilityRunRequest, type Perturbation } from "@/lib/api/fragility";
import { useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, EvidenceRef, Facts, HelpTip, Inspector, InspectorSection, Panel } from "@/components/ui";
import { DeclForm, ErrorLine, ExamPage, Field, FieldGroup, Tally, examClass as x } from "../examine/ExamParts";
import { RunPanel, type RunRow } from "./RunPanel";
import { VERDICT, eligibleText, outcomeText, signed } from "./fragilityText";

const QUANTITY = { peak_bucket_count: "Largest bucket count", counted_records: "Counted records" } as const;
type Gran = "hour" | "day" | "week" | "month";

function TimelineForm({ messageFiles, busy, onRun, onCancel }: { messageFiles: string[]; busy: boolean; onRun: (b: FragilityRunRequest) => void; onCancel: () => void }) {
  const [quantity, setQuantity] = useState<keyof typeof QUANTITY>("peak_bucket_count");
  const [granularity, setGranularity] = useState<Gran>("day");
  const [tolerance, setTolerance] = useState("1");
  const [zone, setZone] = useState("");
  const tol = Number(tolerance);
  const perturbations: Perturbation[] = [
    ...messageFiles.map((file_id) => ({ kind: "exclude_exhibit" as const, file_id })),
    { kind: "include_assumed", value: true },
    ...(zone.trim() ? [{ kind: "timezone" as const, timezone: zone.trim() }] : []),
  ];
  const ok = messageFiles.length > 0 && Number.isFinite(tol) && tol >= 0 && tolerance.trim() !== "";
  return (
    <DeclForm
      label="New timeline fragility run"
      onSubmit={() => {
        if (ok)
          onRun({
            input: { analysis: "timeline_counts", quantity, granularity, timezone: "UTC", include_assumed: false, file_ids: [], account_refs: [] },
            tolerance: { absolute: tol, unit: "records" },
            perturbations,
          } as FragilityRunRequest);
      }}
      note={`Declared before the run: ${perturbations.length} perturbations (leave out each of ${messageFiles.length} message exhibits, count assumed times${zone.trim() ? ", the extra zone" : ""}).`}
      actions={
        <>
          <Button type="submit" variant="primary" disabled={!ok || busy}>
            Run
          </Button>
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          <Tally>The plane-measurement plan across several views is declared through the API.</Tally>
        </>
      }
    >
      <FieldGroup>
        <Field label="Quantity">
          <select value={quantity} onChange={(e) => setQuantity(e.target.value as keyof typeof QUANTITY)}>
            {Object.entries(QUANTITY).map(([k, t]) => (
              <option key={k} value={k}>
                {t}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Bucket">
          <select value={granularity} onChange={(e) => setGranularity(e.target.value as Gran)}>
            {(["hour", "day", "week", "month"] as const).map((g) => (
              <option key={g} value={g}>
                {g}
              </option>
            ))}
          </select>
        </Field>
        <Field label="Tolerance (records)">
          <input inputMode="decimal" value={tolerance} onChange={(e) => setTolerance(e.target.value)} />
        </Field>
        <Field label="Also try zone (optional)" hint="An IANA zone, e.g. Europe/London">
          <input placeholder="e.g. Europe/London" maxLength={64} value={zone} onChange={(e) => setZone(e.target.value)} />
        </Field>
      </FieldGroup>
    </DeclForm>
  );
}

export default function FragilityView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const tz = w.loc.scope.tz;
  const messageFiles = w.caseData.files.map((x) => x.file_id);
  const [runs, setRuns] = useState<FragilityRunOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [active, setActive] = useState<{ run: FragilityRun; row: RunRow } | null>(null);

  const load = useCallback(
    () =>
      fragilityApi
        .list(caseId)
        .then((r) => setRuns(expectKeys(r, "runs").runs))
        .catch((e: unknown) => setError(errorText(e, "The fragility runs could not be read."))),
    [caseId],
  );
  useEffect(() => {
    void load();
  }, [load, w.epoch]);

  const run = async (body: FragilityRunRequest) => {
    setBusy(true);
    setError(null);
    try {
      await fragilityApi.run(caseId, body);
      setAdding(false);
      await load();
    } catch (e) {
      setError(errorText(e, "The fragility run failed."));
    } finally {
      setBusy(false);
    }
  };
  const rerun = (r: FragilityRun) => void run({ input: r.plan.input, tolerance: r.plan.tolerance, perturbations: r.plan.perturbations } as FragilityRunRequest);

  /** Evidence scoped to one exhibit (an image view opens selected). */
  const openExhibit = (r: FragilityRun, fileId: string) => {
    const view = r.plan.input.analysis === "plane_measurement" ? r.plan.input.views.find((v) => v.image.file_id === fileId) : undefined;
    w.go({ tab: "evidence", scope: { fileIds: [fileId] }, params: view ? { x: `${fileId}.${view.image.parse_revision}.i` } : {} }, true);
  };

  const shown = [...(runs ?? [])].reverse();
  const p = active?.row.p ?? null;
  return (
    <ExamPage testId="fragility">
      <Panel
        title="Fragility"
        titleId="fragility-h"
        meta={runs ? `${runs.length} run${runs.length === 1 ? "" : "s"}` : undefined}
        help={
          <HelpTip title="Fragility">
            Reruns of a supported analysis under exclusions and parameter changes declared before the run. Results are derived measurements: a change beyond
            the declared tolerance shows what the result depends on, not which account of events is true. A run of an experimental method keeps its
            EXPERIMENTAL notice.
          </HelpTip>
        }
        actions={
          !adding && (
            <Button small icon="plus" onClick={() => setAdding(true)} aria-expanded={adding}>
              New timeline run
            </Button>
          )
        }
      >
        {adding ? (
          <TimelineForm messageFiles={messageFiles} busy={busy} onRun={(b) => void run(b)} onCancel={() => setAdding(false)} />
        ) : (
          <p className={x.note}>
            Descriptive: what a result depends on under the changes you declare. Nothing here validates the method it reruns.
          </p>
        )}
        <ErrorLine>{error}</ErrorLine>
      </Panel>
      {runs && !runs.length && <AvailabilityState kind="empty" title="No fragility runs yet.">Declare a timeline run above, or a plane-measurement plan through the API.</AvailabilityState>}
      {shown.map((r) => (
        <RunPanel
          key={r.run.run_id}
          out={r}
          tz={tz}
          busy={busy}
          activeKey={active?.run.run_id === r.run.run_id ? active.row.key : null}
          onActive={(row) => setActive(row ? { run: r.run, row } : null)}
          onOpenExhibit={(fid) => openExhibit(r.run, fid)}
          onRerun={rerun}
        />
      ))}
      {active && (
        <Inspector title={active.row.label} subtitle="Fragility · run row" onClose={() => setActive(null)}>
          <InspectorSection title="Outcome">
            <Facts
              items={[
                ["Result", outcomeText(p ? p.outcome : active.run.baseline)],
                ["Change", p?.change != null ? signed(p.change, active.run.plan.tolerance.unit) : "–"],
                ["Versus tolerance", p ? VERDICT[p.verdict] : "–"],
                ["Eligible", eligibleText(p ? p.outcome : active.run.baseline)],
              ]}
            />
          </InspectorSection>
          {p?.driver && (
            <InspectorSection title="Driving exhibit">
              <EvidenceRef value={p.driver.file_id} onOpen={() => openExhibit(active.run, p.driver?.file_id ?? "")} openLabel="Open in Evidence" />
              <Facts
                items={[
                  ["Basis", p.driver.basis === "largest_part_change" ? "largest part change" : p.driver.basis],
                  ["Control", p.driver.point_id ?? "–"],
                  ["Same bytes as", p.driver.same_source_as.join(", ") || "none"],
                ]}
              />
            </InspectorSection>
          )}
        </Inspector>
      )}
    </ExamPage>
  );
}
