"use client";

// Settings > Models and tools > Local language models (AI-RT): each registered model with its
// pin, file hashes, evaluation status, install state, availability and what turns it on, plus
// the runtime the service detected (GET /v1/settings/models, read-only). Nothing here installs,
// downloads or enables a model. The endpoint URL is never shown.
import { useCallback, useEffect, useState } from "react";
import { bytesText, settingsApi, type LocalModel, type ModelsStatus } from "@/lib/api/settings";
import { AvailabilityState, DataTable, Icon, Panel, type Column } from "@/components/ui";
import g from "@/components/global/global.module.css";

const AVAILABILITY: Record<
  LocalModel["availability"],
  {
    text: string;
    tone: "ok" | "muted" | "warn" | "danger";
    icon: "check" | "lock" | "warning";
  }
> = {
  available: { text: "Available", tone: "ok", icon: "check" },
  not_selected: { text: "Not selected", tone: "muted", icon: "lock" },
  no_runtime: { text: "No runtime", tone: "muted", icon: "lock" },
  runtime_unavailable: {
    text: "Runtime unavailable",
    tone: "warn",
    icon: "lock",
  },
  pin_mismatch: {
    text: "Refused: pin mismatch",
    tone: "danger",
    icon: "warning",
  },
};
const INSTALLED: Record<LocalModel["install_state"], string> = {
  installed: "Installed, hash-verified",
  missing: "Not installed",
  incomplete: "Incomplete",
  unverified: "Present, not verified",
};
const EVALUATION: Record<LocalModel["evaluation_status"], string> = {
  unevaluated: "Unevaluated",
  dev_only: "Development families only",
  passed_release_gate: "Passed release gate",
  failed_release_gate: "Failed release gate",
};
const RUNTIME = { llama_cpp: "llama.cpp", ollama: "Ollama" } as const;

function runtimeText(s: ModelsStatus): string {
  const r = s.runtime;
  if (!r.configured) return "No runtime configured.";
  if (r.endpoint_loopback === false) return "Refused: the configured endpoint is not loopback.";
  if (!r.kind) return "Configured, but no runtime answered.";
  return `${RUNTIME[r.kind]} ${r.version ?? ""}, ${r.healthy ? "ready" : "not ready"}.`;
}

const COLUMNS: Column<LocalModel>[] = [
  {
    id: "model",
    header: "Model",
    cell: (m) => (
      <span>
        {m.model_id}
        <br />
        <span className={g.muted}>served as </span>
        <code className={g.mono}>{m.served_name}</code>
      </span>
    ),
    sortValue: (m) => m.model_id,
    width: "26%",
  },
  {
    id: "rev",
    header: "Revision",
    cell: (m) => (
      <code className={g.mono} title={m.revision}>
        {m.revision.slice(0, 12)}
      </code>
    ),
    width: "12%",
  },
  {
    id: "installed",
    header: "Installed",
    cell: (m) => INSTALLED[m.install_state],
    width: "15%",
  },
  {
    id: "eval",
    header: "Evaluation",
    cell: (m) => EVALUATION[m.evaluation_status] + (m.evaluation_run_id ? ` (${m.evaluation_run_id})` : ""),
    width: "15%",
  },
  {
    id: "avail",
    header: "Availability",
    cell: (m) => (
      <span>
        <span className={g.state} data-tone={AVAILABILITY[m.availability].tone}>
          <Icon name={AVAILABILITY[m.availability].icon} size={13} />
          {AVAILABILITY[m.availability].text}
        </span>
        <br />
        <span className={g.muted}>{m.availability_detail}</span>
      </span>
    ),
    sortValue: (m) => m.availability,
  },
];

function ModelDetails({ m }: { m: LocalModel }) {
  return (
    <details className={g.row} style={{ display: "block" }}>
      <summary className={g.rowLabel}>{m.model_id}: pin, files and how to turn it on</summary>
      <dl className={g.rowValue} style={{ marginTop: 8 }}>
        <dt className={g.muted}>Revision</dt>
        <dd>
          <code className={g.mono}>{m.revision}</code>
        </dd>
        <dt className={g.muted}>Licence, context, purpose</dt>
        <dd>
          {m.licence}, {m.context_tokens.toLocaleString("en-GB")} tokens. {m.purpose}
        </dd>
        <dt className={g.muted}>Files (SHA-256)</dt>
        {m.files.map((f) => (
          <dd key={f.path}>
            <code className={g.mono}>{f.path}</code> {bytesText(f.size_bytes)}
            {f.path === m.weights_file ? ", weights" : ""}
            <br />
            <code className={g.mono}>{f.sha256}</code>
          </dd>
        ))}
        <dt className={g.muted}>Turned on by</dt>
        <dd>
          <ol style={{ margin: 0, paddingLeft: 18 }}>
            {m.turn_on.map((t) => (
              <li key={t}>{t}</li>
            ))}
          </ol>
        </dd>
      </dl>
    </details>
  );
}

function RuntimeRow({ s }: { s: ModelsStatus }) {
  const shared = s.runtime.deployment === "workstation";
  return (
    <div className={g.row}>
      <div>
        <div className={g.rowLabel}>Runtime</div>
        <p className={g.rowHint}>A loopback llama.cpp or Ollama server, checked on every request.</p>
      </div>
      <div className={g.rowValue} data-testid="local-runtime">
        {runtimeText(s)}
        <span className={g.source}>
          {shared ? "Deployment: workstation (one examiner; the runtime may reuse its prompt cache)." : "Deployment: agency server (shared; no prompt cache is reused between requests)."}
        </span>
      </div>
    </div>
  );
}

export function LocalModelsPanel() {
  const [s, setS] = useState<ModelsStatus | null>(null);
  const [error, setError] = useState(false);
  const load = useCallback(() => {
    setError(false);
    settingsApi
      .models()
      .then(setS)
      .catch(() => setError(true));
  }, []);
  useEffect(load, [load]);
  return (
    <Panel title="Local language models" titleId="mt-local-h" meta={s ? `${s.models.length} registered` : undefined} flush data-testid="local-models">
      {error && (
        <div style={{ padding: 12 }}>
          <AvailabilityState kind="unavailable" title="The local service did not answer" action={{ label: "Try again", onClick: load }}>
            The model registry is read from the Ryuzaki service on this computer. Start it, then try again.
          </AvailabilityState>
        </div>
      )}
      {!error && !s && <p className={g.panelNote}>Reading the model registry…</p>}
      {s && (
        <>
          <RuntimeRow s={s} />
          {!s.registry_valid && (
            <div style={{ padding: 12 }}>
              <AvailabilityState kind="unavailable" title="The model registry is missing or invalid">
                No local model can run until <code>{s.registry_controlled_by}</code> names a valid registry.
              </AvailabilityState>
            </div>
          )}
          <DataTable
            caption="Registered local language models"
            hideCaption
            columns={COLUMNS}
            rows={s.models}
            rowKey={(m) => `${m.model_id}@${m.revision}`}
            empty="No model is registered. Investigation jobs use the deterministic baseline only."
          />
          {s.models.map((m) => (
            <ModelDetails key={`${m.model_id}@${m.revision}`} m={m} />
          ))}
          <p className={g.panelNote}>
            Models are installed by an administrator from a pinned revision or a verified offline bundle; the service never downloads one. A model answers only if the runtime reports exactly the
            pinned weights. Evaluation status stays &quot;Unevaluated&quot; until a recorded run decides it. Per-case request records ({s.request_log}) hold counts and timings, never prompt or
            response text. Models folder: <code>{s.models_dir}</code>, set by <code>{s.models_dir_controlled_by}</code>.
          </p>
        </>
      )}
    </Panel>
  );
}
