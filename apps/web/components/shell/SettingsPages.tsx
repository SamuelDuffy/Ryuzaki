"use client";

// Settings > Preferences (per viewer, this browser only) and Settings > Models (what the local
// service reports as installed). Changing a preference never edits an exhibit's timestamp, a case
// scope or a saved filter: the display zone here applies to global lists (Cases, Processing);
// inside a case the scope's own zone applies.
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { ModelsResponse } from "@/lib/api/types";
import { zoneList } from "@/lib/caseScope";
import { DEFAULT_PREFS, readPrefs, writePrefs, type Prefs } from "@/lib/prefs";
import { AvailabilityState, DataTable, Panel, StatusLabel, Timestamp, ViewHeader, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import s from "./settings.module.css";

export function PreferencesPage() {
  const [p, setP] = useState<Prefs>(DEFAULT_PREFS);
  const [zones, setZones] = useState<string[]>(["UTC"]);
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    setP(readPrefs());
    setZones(zoneList());
    setNow(Date.now());
  }, []);
  const change = (next: Partial<Prefs>) => {
    const v = { ...p, ...next };
    setP(v);
    writePrefs(v);
  };
  return (
    <main id="main" className={s.main}>
      <ViewHeader title="Preferences" description="Kept in this browser only. They change how things are shown, never what is recorded." />
      <Panel flush aria-label="Display preferences">
        <div className={s.row}>
          <div>
            <div className={s.rowLabel} id="pref-theme">Theme</div>
            <p className={s.rowHint}>Light is the default for printing and review.</p>
          </div>
          <div className={s.choices} role="radiogroup" aria-labelledby="pref-theme">
            {(["light", "dark"] as const).map((t) => (
              <label key={t}>
                <input type="radio" name="theme" checked={p.theme === t} onChange={() => change({ theme: t })} />
                {t === "light" ? "Light" : "Dark"}
              </label>
            ))}
          </div>
        </div>
        <div className={s.row}>
          <div>
            <div className={s.rowLabel} id="pref-density">Density</div>
            <p className={s.rowHint}>Row height of every table.</p>
          </div>
          <div className={s.choices} role="radiogroup" aria-labelledby="pref-density">
            {(["compact", "comfortable"] as const).map((d) => (
              <label key={d}>
                <input type="radio" name="density" checked={p.density === d} onChange={() => change({ density: d })} />
                {d === "compact" ? "Compact" : "Comfortable"}
              </label>
            ))}
          </div>
        </div>
        <div className={s.row}>
          <div>
            <label className={s.rowLabel} htmlFor="pref-zone">
              Display time zone for lists
            </label>
            <p className={s.rowHint}>Cases and Processing. Inside a case, the case scope&apos;s zone applies. Every time shows its zone.</p>
          </div>
          <div style={{ display: "grid", gap: 6 }}>
            <select id="pref-zone" className={u.input} style={{ maxWidth: 280 }} value={p.zone} onChange={(e) => change({ zone: e.target.value })}>
              {zones.map((z) => (
                <option key={z} value={z}>
                  {z.replace(/_/g, " ")}
                </option>
              ))}
            </select>
            <span className={s.rowHint}>
              Now: {now !== null && <Timestamp value={now} zone={p.zone} />}
            </span>
          </div>
        </div>
      </Panel>
    </main>
  );
}

type Model = ModelsResponse["models"][number];
const SEMANTICS: Record<Model["score_semantics"], string> = {
  uncalibrated_similarity: "Uncalibrated similarity",
  uncalibrated_distance: "Uncalibrated distance",
  calibrated_probability: "Calibrated",
};

export function ModelsPage() {
  const [models, setModels] = useState<Model[] | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    api
      .listModels()
      .then((r) => setModels(r.models))
      .catch(() => setError(true));
  }, []);
  const cols: Column<Model>[] = [
    { id: "profile", header: "Profile", cell: (m) => m.model_profile, sortValue: (m) => m.model_profile, width: "22%", mono: true },
    { id: "version", header: "Version", cell: (m) => m.model_version, width: "16%", mono: true },
    { id: "scores", header: "Score", cell: (m) => SEMANTICS[m.score_semantics], width: "20%" },
    { id: "kind", header: "Status", cell: (m) => (m.is_mock ? "Mock (testing only)" : <StatusLabel status={m.calibrated ? "validated" : "descriptive"} />), width: "16%" },
    { id: "desc", header: "Description", cell: (m) => m.description },
  ];
  return (
    <main id="main" className={s.main} style={{ maxWidth: 1080 }}>
      <ViewHeader title="Models" description="Model profiles the local service reports as installed. A calibrated score is calibrated on its named validation population only." />
      {error && (
        <AvailabilityState kind="unavailable" title="The local service did not answer" action={{ label: "Try again", onClick: () => window.location.reload() }}>
          Model availability is read from the Ryuzaki service on this computer.
        </AvailabilityState>
      )}
      {!error && models === null && <p className={s.rowHint}>Reading installed models…</p>}
      {models && (
        <Panel flush>
          <DataTable caption="Installed model profiles" hideCaption columns={cols} rows={models} rowKey={(m) => m.model_profile} empty="No model is installed: comparisons are unavailable; descriptive case measurements still work." />
        </Panel>
      )}
    </main>
  );
}
