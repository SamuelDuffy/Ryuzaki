"use client";

// BT01 (experimental): saved clock declarations, one numbered version per save and device, and
// (inside the Timeline) the policy that decides what the Timeline's reconciled lane draws. Saved
// declarations are used only when the examiner picks "Saved declarations"; nothing is applied by
// default. Outside the Timeline the policy control is not offered: the table says how each
// version would be used under the saved policy.
import type { CaseDeclaredClocksResponse, DeviceLogOut, SavedClockDeclaration } from "@/lib/api/types";
import { Button, DataTable, HelpTip, Panel, Timestamp, type Column } from "@/components/ui";
import { DeclForm, ErrorLine, Field, FieldGroup, examClass as x } from "../examine/ExamParts";
import c from "./clocks.module.css";

export type LanePolicy = "visit" | "latest_saved" | "off";

const REASON: Record<string, string> = {
  unknown_file: "a log it names is no longer in the case",
  ref_not_found: "a row it names is no longer in the log",
  revision_incompatible: "a log it names changed",
  source_unavailable: "a log it names cannot be read",
};

export function ClockDeclarations({
  logs,
  saved,
  declared,
  policy,
  onPolicy,
  device,
  onDevice,
  onSave,
  onLoad,
  busy,
  error,
  tz,
}: {
  logs: DeviceLogOut[];
  saved: SavedClockDeclaration[];
  declared: CaseDeclaredClocksResponse | null;
  policy: LanePolicy;
  /** Absent outside the Timeline: there is no lane to draw. */
  onPolicy?: (p: LanePolicy) => void;
  device: string;
  onDevice: (fileId: string) => void;
  onSave: () => void;
  onLoad: (d: SavedClockDeclaration) => void;
  busy: boolean;
  error: string | null;
  tz: string;
}) {
  const latest = new Map<string, number>();
  for (const d of saved) latest.set(d.device_file_id, Math.max(latest.get(d.device_file_id) ?? 0, d.version));
  const applied = new Map((declared?.items ?? []).map((i) => [`${i.declaration.device_file_id}:${i.declaration.version}`, i]));
  const saving = !onPolicy || policy === "latest_saved";
  const underPolicy = (d: SavedClockDeclaration) => {
    if (!saving) return "–";
    if (latest.get(d.device_file_id) !== d.version) return "older version, not used";
    const i = applied.get(`${d.device_file_id}:${d.version}`);
    if (!i) return "loading";
    if (i.status === "unavailable") return `not used: ${REASON[i.reason ?? ""] ?? (i.reason ?? "unavailable").replaceAll("_", " ")}`;
    return `used (${i.result?.status ?? "–"})`;
  };

  const cols: Column<SavedClockDeclaration>[] = [
    { id: "dev", header: "Device", cell: (d) => <span className={x.mono}>{d.device_file_id}</span>, sortValue: (d) => d.device_file_id, width: "72px" },
    { id: "v", header: "Version", cell: (d) => d.version, sortValue: (d) => d.version, align: "end", width: "72px" },
    { id: "ref", header: "Reference", cell: (d) => <span className={x.mono}>{d.body.reference_file_id}</span>, width: "86px" },
    { id: "model", header: "Model", cell: (d) => (d.body.model === "drift" ? `linear drift within ${d.body.drift_ppm_max} ppm` : "offset only") },
    { id: "a", header: "Anchors", cell: (d) => d.body.anchors.length, align: "end", width: "76px" },
    { id: "t", header: "To place", cell: (d) => d.body.targets.length, align: "end", width: "76px" },
    { id: "at", header: "Saved", cell: (d) => <Timestamp value={d.saved_at} zone={tz} />, sortValue: (d) => d.saved_at, nowrap: true, width: "172px" },
    { id: "sha", header: "SHA-256", cell: (d) => <span title={d.declaration_sha256}>{d.declaration_sha256.slice(0, 12)}</span>, mono: true, width: "112px" },
    { id: "use", header: onPolicy ? "In the Timeline lane" : "Under the saved policy", cell: underPolicy, width: "20%" },
    {
      id: "load",
      header: "Action",
      cell: (d) => (
        <Button small variant="ghost" onClick={() => onLoad(d)} aria-label={`Load ${d.device_file_id} version ${d.version}`}>
          Load
        </Button>
      ),
      width: "84px",
    },
  ];

  return (
    <Panel
      title="Saved declarations"
      titleId="clk-saved-h"
      meta={saved.length ? `${saved.length}` : undefined}
      flush
      data-testid="clock-declarations"
      help={
        <HelpTip title="Saved declarations">
          Saving keeps the anchors that include a device, its resets and its rows to place, under the reference, model and bounds of the setup, as that
          device&apos;s next numbered version. Earlier versions are kept unchanged. Load puts a version back into the setup.
          {onPolicy ? " The Timeline lane draws saved declarations only when you choose them here." : " The Timeline's Clocks section chooses whether its lane draws them."}
        </HelpTip>
      }
    >
      <div className={c.formBox}>
        <DeclForm
          label="Saved clock declarations"
          onSubmit={onSave}
          actions={
            <Button type="submit" icon="check" disabled={busy || !device}>
              Save declaration
            </Button>
          }
        >
          <FieldGroup>
            <Field label="Save as the declaration of">
              <select value={device} onChange={(e) => onDevice(e.target.value)}>
                {logs.map((l) => (
                  <option key={l.file_id} value={l.file_id}>
                    {l.file_id} {l.filename}
                  </option>
                ))}
              </select>
            </Field>
            {onPolicy && (
              <Field label="Timeline lane" hint="What the Timeline's reconciled lane draws">
                <select value={policy} onChange={(e) => onPolicy(e.target.value as LanePolicy)}>
                  <option value="visit">This visit&apos;s fit</option>
                  <option value="latest_saved">Saved declarations (latest version of each device)</option>
                  <option value="off">Off</option>
                </select>
              </Field>
            )}
          </FieldGroup>
        </DeclForm>
        <ErrorLine>{error}</ErrorLine>
      </div>
      {saved.length > 0 && (
        <DataTable
          caption="Saved clock declarations"
          hideCaption
          columns={cols}
          rows={saved}
          rowKey={(d) => `${d.device_file_id}:${d.version}`}
          rowAttrs={(d) => ({ "data-testid": `decl-${d.device_file_id}-v${d.version}` })}
        />
      )}
    </Panel>
  );
}
