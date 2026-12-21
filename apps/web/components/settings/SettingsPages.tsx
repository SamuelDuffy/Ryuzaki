"use client";

// Settings pages. Preferences are per viewer (this browser only); everything else is what the
// local service reports it actually uses (GET /v1/settings/effective, GET /v1/models), shown as
// the effective value beside the setting that controls it. Nothing here edits a case, an
// exhibit's timestamp or a saved filter: the display zone applies to global lists only, and
// inside a case the case scope's own zone applies.
import Link from "next/link";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, apiBaseUrl } from "@/lib/api/client";
import { bytesText, settingsApi, type EffectiveSettings, type ToolStatus } from "@/lib/api/settings";
import type { CaseSummary, ModelsResponse } from "@/lib/api/types";
import { zoneList } from "@/lib/caseScope";
import { DEFAULT_PREFS, readPrefs, writePrefs, type Prefs } from "@/lib/prefs";
import { AvailabilityState, DataTable, HelpTip, Icon, Panel, StatusLabel, Timestamp, ViewHeader, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Crumbs } from "@/components/global/frames";
import { LocalModelsPanel } from "./LocalModelsPanel";
import g from "@/components/global/global.module.css";

const DAY = 86_400_000;
const SOURCE: Record<EffectiveSettings["storage"]["cases_dir_source"], ReactNode> = {
  environment: <code>RYUZAKI_CASES_DIR</code>,
  default: "the default (data/cases in this installation)",
  service: "the program that started the service (a demo or test harness)",
};

export function Page({ title, description, help, children, wide }: { title: string; description: string; help?: ReactNode; children: ReactNode; wide?: boolean }) {
  return (
    <main id="main" className={`${g.page}${wide ? "" : ` ${g.narrow}`}`}>
      <Crumbs trail={[{ label: "Settings", href: "/settings" }, { label: title }]} />
      <ViewHeader title={title} description={description} help={help} />
      {children}
    </main>
  );
}

/** One setting: what it is (left), its effective value and where it comes from (right). */
function Row({ label, hint, id, children }: { label: ReactNode; hint?: ReactNode; id?: string; children: ReactNode }) {
  return (
    <div className={g.row}>
      <div>
        <div className={g.rowLabel} id={id}>
          {label}
        </div>
        {hint && <p className={g.rowHint}>{hint}</p>}
      </div>
      <div className={g.rowValue}>{children}</div>
    </div>
  );
}

function From({ children }: { children: ReactNode }) {
  return <span className={g.source}>Set by {children}</span>;
}

function useEffective() {
  const [s, setS] = useState<EffectiveSettings | null>(null);
  const [error, setError] = useState(false);
  const load = useCallback(() => {
    setError(false);
    settingsApi
      .effective()
      .then(setS)
      .catch(() => setError(true));
  }, []);
  useEffect(load, [load]);
  return { s, error, retry: load };
}

function ServiceDown({ retry }: { retry: () => void }) {
  return (
    <AvailabilityState kind="unavailable" title="The local service did not answer" action={{ label: "Try again", onClick: retry }}>
      These values are read from the Ryuzaki service on this computer. Start it, then try again.
    </AvailabilityState>
  );
}

// ------------------------------------------------------------------------------ Preferences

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
    <Page title="Preferences" description="Kept in this browser only. They change how things are shown, never what is recorded.">
      <Panel title="Display" titleId="pref-display-h" flush>
        <Row label="Theme" id="pref-theme" hint="Light is the default for printing and review.">
          <div className={g.choices} role="radiogroup" aria-labelledby="pref-theme">
            {(["light", "dark"] as const).map((t) => (
              <label key={t}>
                <input type="radio" name="theme" checked={p.theme === t} onChange={() => change({ theme: t })} />
                {t === "light" ? "Light" : "Dark"}
              </label>
            ))}
          </div>
        </Row>
        <Row label="Density" id="pref-density" hint="Row height of every table.">
          <div className={g.choices} role="radiogroup" aria-labelledby="pref-density">
            {(["compact", "comfortable"] as const).map((d) => (
              <label key={d}>
                <input type="radio" name="density" checked={p.density === d} onChange={() => change({ density: d })} />
                {d === "compact" ? "Compact" : "Comfortable"}
              </label>
            ))}
          </div>
        </Row>
        <Row
          label={<label htmlFor="pref-zone">Display time zone for lists</label>}
          hint="Cases and Processing. Inside a case, the case scope's zone applies. Every time shows its zone."
        >
          <select id="pref-zone" className={u.input} style={{ width: 280, maxWidth: "100%" }} value={p.zone} onChange={(e) => change({ zone: e.target.value })}>
            {zones.map((z) => (
              <option key={z} value={z}>
                {z.replace(/_/g, " ")}
              </option>
            ))}
          </select>
          <span className={g.source}>Now: {now !== null && <Timestamp value={now} zone={p.zone} />}</span>
        </Row>
      </Panel>
      <Panel title="Keyboard" titleId="pref-keys-h" flush>
        <Row label="Shortcuts" hint="Every screen lists its own keys in the overlay.">
          <span>
            Press <kbd className={u.kbd}>?</kbd> anywhere for the list. <kbd className={u.kbd}>g</kbd> then <kbd className={u.kbd}>h</kbd>, <kbd className={u.kbd}>p</kbd> or{" "}
            <kbd className={u.kbd}>s</kbd> goes to Cases, Processing or Settings.
          </span>
        </Row>
      </Panel>
    </Page>
  );
}

// ------------------------------------------------------------------------------ Storage

function retentionLeft(c: CaseSummary, now: number): number {
  return Math.ceil((new Date(c.delete_after).getTime() - now) / DAY);
}

export function StoragePage() {
  const { s, error, retry } = useEffective();
  const [cases, setCases] = useState<CaseSummary[] | null>(null);
  const [now, setNow] = useState(0);
  const [zone, setZone] = useState("UTC");
  useEffect(() => {
    setNow(Date.now());
    setZone(readPrefs().zone);
    api
      .listCases()
      .then(setCases)
      .catch(() => setCases(null));
  }, []);
  const cols: Column<CaseSummary>[] = [
    {
      id: "name",
      header: "Case",
      cell: (c) => (
        <Link href={`/case/${c.case_id}`} className={u.link}>
          {c.name}
        </Link>
      ),
      sortValue: (c) => c.name,
    },
    { id: "ex", header: "Exhibits", cell: (c) => c.n_exhibits, sortValue: (c) => c.n_exhibits, align: "end", width: "96px" },
    { id: "days", header: "Retention", cell: (c) => `${c.retention_days} days`, sortValue: (c) => c.retention_days, align: "end", width: "110px" },
    { id: "until", header: "Deleted after", cell: (c) => <Timestamp value={c.delete_after} zone={zone} />, sortValue: (c) => c.delete_after, width: "210px" },
    {
      id: "left",
      header: "Left",
      cell: (c) => {
        const d = retentionLeft(c, now || Date.now());
        return <span className={g.state} data-tone={d <= 7 ? "warn" : undefined}>{d <= 0 ? "Due now" : `${d} day${d === 1 ? "" : "s"}`}</span>;
      },
      sortValue: (c) => c.delete_after,
      align: "end",
      width: "96px",
    },
  ];
  return (
    <Page
      title="Storage and retention"
      description="Where cases are kept on this computer, how long they are kept, and the limits on what can be added."
      help={
        <HelpTip title="Storage and retention">
          These are the values the local service uses now. They are set when the service starts, not here. A case&apos;s own retention policy (basis, export and sharing rules) is declared on a lab request in
          Processing.
        </HelpTip>
      }
      wide
    >
      {error && <ServiceDown retry={retry} />}
      {!error && !s && <p className={g.note} role="status">Reading the service&apos;s settings…</p>}
      {s && (
        <div className={g.cols}>
          <div style={{ display: "grid", gap: 16, alignContent: "start", minWidth: 0 }}>
            <Panel title="Local storage" titleId="st-local-h" flush>
              <Row label="Cases folder" hint="Case metadata and every exhibit's bytes. Nothing is sent elsewhere.">
                <code className={g.mono} data-testid="cases-dir">
                  {s.storage.cases_dir}
                </code>
                <From>{SOURCE[s.storage.cases_dir_source]}</From>
              </Row>
              <Row label="Cases kept">{s.storage.n_cases.toLocaleString("en-GB")}</Row>
              <Row label="Space used" hint="Everything under the cases folder now, including review and lab records.">
                {bytesText(s.storage.stored_bytes)}
              </Row>
            </Panel>
            <Panel title="Retention by case" titleId="st-cases-h" meta={cases ? `${cases.length}` : undefined} flush>
              {cases ? (
                <DataTable caption="Retention of each case" hideCaption columns={cols} rows={cases} rowKey={(c) => c.case_id} defaultSort={{ column: "until", dir: "asc" }} empty="No case is kept on this computer." />
              ) : (
                <p className={g.panelNote}>The case list could not be read.</p>
              )}
            </Panel>
          </div>
          <div style={{ display: "grid", gap: 16, alignContent: "start", minWidth: 0 }}>
            <Panel title="Retention defaults" titleId="st-ret-h" flush>
              <Row label="New case" hint="How long a new case is kept unless its retention is changed.">
                <span data-testid="retention-default">{s.retention.default_days} days</span>
                <From>
                  the service setting <code>case_retention_days</code>
                </From>
              </Row>
              <Row label="Longest allowed">
                {s.retention.max_days} days
                <From>
                  <code>max_case_retention_days</code>
                </From>
              </Row>
              <Row label="Expired cases">{s.retention.purge}</Row>
              <Row label="Case policies" hint="Basis, export and sharing rules for one case.">
                <Link href="/lab" className={u.link}>
                  Declared on a request in Processing
                </Link>
              </Row>
            </Panel>
            <Panel title="Limits" titleId="st-lim-h" flush>
              <Row label="Chat or text exhibit">{bytesText(s.limits.max_file_bytes)}</Row>
              <Row label="Image, PDF, media or other">{bytesText(s.limits.max_artifact_bytes)}</Row>
              <Row label="Exhibits per case">{s.limits.max_case_files.toLocaleString("en-GB")}</Row>
              <Row label="Intake batch" hint="Files added at once to one case.">
                {s.limits.intake_max_items} files, {bytesText(s.limits.intake_max_batch_bytes)} in all; {s.limits.intake_max_open_batches} open batches per case
              </Row>
              <Row label="Idle batch" hint="Its staged files are deleted and the batch is marked abandoned.">
                Abandoned after {s.limits.intake_idle_abandon_hours} hours
              </Row>
            </Panel>
          </div>
        </div>
      )}
    </Page>
  );
}

// ------------------------------------------------------------------------------ Models and tools

type Model = ModelsResponse["models"][number];
const SEMANTICS: Record<Model["score_semantics"], string> = {
  uncalibrated_similarity: "Uncalibrated similarity",
  uncalibrated_distance: "Uncalibrated distance",
  calibrated_probability: "Calibrated",
};

function Availability({ ok, yes = "Available", no = "Not configured" }: { ok: boolean; yes?: string; no?: string }) {
  return (
    <span className={g.state} data-tone={ok ? "ok" : "muted"}>
      <Icon name={ok ? "check" : "lock"} size={13} />
      {ok ? yes : no}
    </span>
  );
}

export function ModelsToolsPage() {
  const [models, setModels] = useState<Model[] | null>(null);
  const [modelsError, setModelsError] = useState(false);
  const { s, error, retry } = useEffective();
  const loadModels = useCallback(() => {
    setModelsError(false);
    api
      .listModels()
      .then((r) => setModels(r.models))
      .catch(() => setModelsError(true));
  }, []);
  useEffect(loadModels, [loadModels]);
  const mcols: Column<Model>[] = [
    { id: "profile", header: "Profile", cell: (m) => m.model_profile, sortValue: (m) => m.model_profile, width: "18%", mono: true },
    { id: "version", header: "Version", cell: (m) => m.model_version, width: "22%", mono: true, nowrap: true },
    { id: "scores", header: "Score", cell: (m) => SEMANTICS[m.score_semantics], width: "18%" },
    {
      id: "kind",
      header: "Status",
      cell: (m) => (m.is_mock ? <span className={g.state} data-tone="muted">Mock (testing only)</span> : <StatusLabel status={m.calibrated ? "validated" : "descriptive"} />),
      width: "16%",
    },
    { id: "pop", header: "Calibration population", cell: (m) => m.calibration_population ?? <span className={g.muted}>None</span>, width: "26%" },
  ];
  const tcols: Column<ToolStatus>[] = [
    { id: "label", header: "Tool", cell: (t) => t.label, sortValue: (t) => t.label, width: "30%" },
    { id: "ok", header: "Availability", cell: (t) => <Availability ok={t.available} />, sortValue: (t) => (t.available ? 0 : 1), width: "16%" },
    { id: "by", header: "Turned on by", cell: (t) => <code className={g.mono}>{t.controlled_by}</code>, width: "24%" },
    { id: "absent", header: "Without it", cell: (t) => <span className={g.muted}>{t.when_absent}</span> },
  ];
  return (
    <Page
      title="Models and tools"
      description="What the local service has installed, and what each optional tool changes. A calibrated score is calibrated on its named validation population only."
      help={
        <HelpTip title="Models and tools">
          A comparison needs a model profile. Without the validated profile only the mock is loaded: its output is uncalibrated test output, never a finding. Descriptive case measurements (timeline,
          writing characteristics, evidence review) need no model.
        </HelpTip>
      }
      wide
    >
      <Panel title="Model profiles" titleId="mt-models-h" meta={models ? `${models.length}` : undefined} flush>
        {modelsError && (
          <div style={{ padding: 12 }}>
            <ServiceDown retry={loadModels} />
          </div>
        )}
        {!modelsError && !models && <p className={g.panelNote}>Reading installed models…</p>}
        {models && (
          <DataTable
            caption="Installed model profiles"
            hideCaption
            columns={mcols}
            rows={models}
            rowKey={(m) => m.model_profile}
            empty="No model is installed: comparisons are unavailable; descriptive case measurements still work."
          />
        )}
        {models && models.length > 0 && <p className={g.panelNote}>{models.map((m) => `${m.model_profile}: ${m.description}`).join(" ")}</p>}
      </Panel>
      <Panel title="Local tools" titleId="mt-tools-h" meta={s ? `${s.tools.filter((t) => t.available).length} of ${s.tools.length} available` : undefined} flush>
        {error && (
          <div style={{ padding: 12 }}>
            <ServiceDown retry={retry} />
          </div>
        )}
        {!error && !s && <p className={g.panelNote}>Reading the service&apos;s settings…</p>}
        {s && <DataTable caption="Optional local tools" hideCaption columns={tcols} rows={s.tools} rowKey={(t) => t.tool_id} data-testid="tools-table" />}
        <p className={g.panelNote}>Each tool runs on this computer. A tool is turned on when the service starts; nothing here downloads or enables one.</p>
      </Panel>
      <LocalModelsPanel />
    </Page>
  );
}

// ------------------------------------------------------------------------------ Deployment

export function DeploymentPage() {
  const { s, error, retry } = useEffective();
  const [base, setBase] = useState("");
  useEffect(() => setBase(apiBaseUrl()), []);
  return (
    <Page
      title="Deployment"
      description="How this installation is running: the build every comparison records, the audit trail and the service address."
      help={
        <HelpTip title="Deployment">
          A single-examiner installation on this computer. There are no user accounts or roles yet: role labels on lab steps (requester, lab manager, examiner, custodian) are recorded as declared, not
          authenticated.
        </HelpTip>
      }
    >
      {error && <ServiceDown retry={retry} />}
      {!error && !s && <p className={g.note} role="status">Reading the service&apos;s settings…</p>}
      {s && (
        <>
          <Panel title="Build" titleId="dep-build-h" flush>
            <Row label="Service version">{s.deployment.api_version}</Row>
            <Row label="Build id" hint="Recorded with every comparison and checked by a manifest replay.">
              <code className={g.mono} data-testid="build-id">
                {s.deployment.build_id}
              </code>
              {s.deployment.build_pinned ? (
                <Availability ok yes="Pinned to the code" />
              ) : (
                <span className={g.state} data-tone="warn">
                  <Icon name="warning" size={13} />
                  Names a release, not the code: set <code className={g.mono}>RYUZAKI_BUILD_COMMIT</code>
                </span>
              )}
            </Row>
          </Panel>
          <Panel title="Records" titleId="dep-rec-h" flush>
            <Row label="Audit trail" hint="Ids, hashes, counts and times; never message text.">
              {s.deployment.audit_persistent ? (
                <Availability ok yes="Written to a file and verified at start" />
              ) : (
                <span className={g.state} data-tone="warn">
                  <Icon name="warning" size={13} />
                  In memory only: lost when the service stops
                </span>
              )}
              <From>
                <code>{s.deployment.audit_controlled_by}</code>
              </From>
              <Link href="/settings/integrity" className={u.link}>
                Verify the trail and case logs
              </Link>
            </Row>
            <Row label="Intake worker" hint="Reads and adds files in the background.">
              <Availability ok={s.deployment.intake_worker} yes="Running" no="Off" />
            </Row>
          </Panel>
          <Panel title="Service" titleId="dep-svc-h" flush>
            <Row label="Address" hint="Where this app calls the local service.">
              <code className={g.mono}>{base}</code>
            </Row>
            <Row label="Model profiles loaded">
              {s.deployment.n_model_profiles}
              <span className={g.source}>
                Validated profile: {s.deployment.validated_profile_loaded ? "loaded" : "not loaded"}.{" "}
                <Link href="/settings/models" className={u.link}>
                  Models and tools
                </Link>
              </span>
            </Row>
            <Row label="Accounts and roles">
              <span className={g.muted}>Not available in this deployment: one examiner, on this computer.</span>
            </Row>
          </Panel>
        </>
      )}
    </Page>
  );
}
