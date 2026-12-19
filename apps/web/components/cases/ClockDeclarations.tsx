"use client";

// BT01 (experimental): saved clock declarations, one numbered version per save and device, and
// the policy that decides what the Timeline's reconciled lane draws. Saved declarations are
// used only when the examiner picks "Saved declarations" here; nothing is applied by default.
import type { CaseDeclaredClocksResponse, DeviceLogOut, SavedClockDeclaration } from "@/lib/api/types";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";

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
}: {
  logs: DeviceLogOut[];
  saved: SavedClockDeclaration[];
  declared: CaseDeclaredClocksResponse | null;
  policy: LanePolicy;
  onPolicy: (p: LanePolicy) => void;
  device: string;
  onDevice: (fileId: string) => void;
  onSave: () => void;
  onLoad: (d: SavedClockDeclaration) => void;
  busy: boolean;
  error: string | null;
}) {
  const latest = new Map<string, number>();
  for (const d of saved) latest.set(d.device_file_id, Math.max(latest.get(d.device_file_id) ?? 0, d.version));
  const applied = new Map((declared?.items ?? []).map((i) => [`${i.declaration.device_file_id}:${i.declaration.version}`, i]));
  const underPolicy = (d: SavedClockDeclaration) => {
    if (policy !== "latest_saved") return "–";
    if (latest.get(d.device_file_id) !== d.version) return "older version, not used";
    const i = applied.get(`${d.device_file_id}:${d.version}`);
    if (!i) return "loading";
    if (i.status === "unavailable") return `not used: ${REASON[i.reason ?? ""] ?? (i.reason ?? "unavailable").replaceAll("_", " ")}`;
    return `used (${i.result?.status ?? "–"})`;
  };

  return (
    <div data-testid="clock-declarations">
      <form
        className={m.form}
        aria-label="Saved clock declarations"
        onSubmit={(x) => {
          x.preventDefault();
          onSave();
        }}
      >
        <label className={m.field}>
          Save as the declaration of
          <select value={device} onChange={(x) => onDevice(x.target.value)}>
            {logs.map((l) => (
              <option key={l.file_id} value={l.file_id}>
                {l.file_id} {l.filename}
              </option>
            ))}
          </select>
        </label>
        <button type="submit" className={e.action} disabled={busy || !device}>
          Save declaration
        </button>
        <label className={m.field}>
          Timeline lane
          <select value={policy} onChange={(x) => onPolicy(x.target.value as LanePolicy)}>
            <option value="visit">This visit&apos;s fit</option>
            <option value="latest_saved">Saved declarations (latest version of each device)</option>
            <option value="off">Off</option>
          </select>
        </label>
      </form>
      <p className={m.small}>
        Saving keeps the anchors that include that device, its resets and its rows to place, under the reference, model and bounds above, as the
        device&apos;s next version. Earlier versions are kept unchanged.
      </p>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {saved.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Saved clock declarations">
            <thead>
              <tr>
                <th scope="col">Device</th>
                <th scope="col" className={m.right}>
                  Version
                </th>
                <th scope="col">Reference</th>
                <th scope="col">Model</th>
                <th scope="col" className={m.right}>
                  Anchors
                </th>
                <th scope="col" className={m.right}>
                  To place
                </th>
                <th scope="col">Saved (UTC)</th>
                <th scope="col">SHA-256</th>
                <th scope="col">In the Timeline lane</th>
                <th scope="col">
                  <span className={m.srOnly}>Load</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {saved.map((d) => (
                <tr key={`${d.device_file_id}:${d.version}`} data-testid={`decl-${d.device_file_id}-v${d.version}`}>
                  <td>
                    <span className={v.ex}>{d.device_file_id}</span>
                  </td>
                  <td className={m.num}>{d.version}</td>
                  <td>{d.body.reference_file_id}</td>
                  <td className={m.small}>{d.body.model === "drift" ? `linear drift within ${d.body.drift_ppm_max} ppm` : "offset only"}</td>
                  <td className={m.num}>{d.body.anchors.length}</td>
                  <td className={m.num}>{d.body.targets.length}</td>
                  <td className={m.nowrap}>{d.saved_at.slice(0, 16).replace("T", " ")}</td>
                  <td className={m.mono} title={d.declaration_sha256}>
                    {d.declaration_sha256.slice(0, 12)}
                  </td>
                  <td className={m.small}>{underPolicy(d)}</td>
                  <td className={m.right}>
                    <button type="button" className={m.link} onClick={() => onLoad(d)} aria-label={`Load ${d.device_file_id} version ${d.version}`}>
                      Load
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
