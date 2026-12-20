"use client";

// The Analysis lane's shared parts (Authorship, Writing characteristics, Style change, Content
// reuse): every module puts its input and method setup above its results and its source
// drilldown in the inspector, and every run states its scope, inputs, status, model availability
// and validation status (RunFacts). Load states keep the data-state hooks the specs read.
import { useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api/client";
import type { EvidenceSourceStatus, ModelsResponse } from "@/lib/api/types";
import type { CaseScope } from "@/lib/caseScope";
import { moduleById } from "@/lib/modules/registry";
import { scopeCheck, SCOPE_FIELD_TEXT, type ModuleDef } from "@/lib/modules/types";
import { useWorkspace, WorkspaceContext, type Load, type ScopeAccount } from "@/components/cases/workspace";
import { AvailabilityState, StatusLabel } from "@/components/ui";
import k from "./kit.module.css";

export { k as kit };

// ---------------------------------------------------------------- controls

/** One choice of a few: a labelled group of pressed buttons. */
export function Segmented<V extends string>({
  label,
  options,
  value,
  onChange,
  multi,
}: {
  label: string;
  options: readonly (readonly [V, string])[];
  /** The pressed option, or (multi) the pressed set. */
  value: V | readonly V[];
  onChange: (v: V) => void;
  multi?: boolean;
}) {
  const on = (v: V) => (multi ? (value as readonly V[]).includes(v) : value === v);
  return (
    <span className={k.seg} role="group" aria-label={label}>
      {options.map(([v, text]) => (
        <button key={v} type="button" aria-pressed={on(v)} onClick={() => onChange(v)}>
          {text}
        </button>
      ))}
    </span>
  );
}

/** A labelled control in the setup row. */
export function Control({ label, children }: { label: string; children: ReactNode }) {
  return (
    <span className={k.control}>
      <span aria-hidden="true">{label}</span>
      {children}
    </span>
  );
}

// ---------------------------------------------------------------- modules

/** A registered module by id (the registry is static: a missing id is a programming error). */
export function analysisModule(id: string): ModuleDef {
  const def = moduleById(id);
  if (!def) throw new Error(`module ${id} is not registered`);
  return def;
}

// ---------------------------------------------------------------- models

type Model = ModelsResponse["models"][number];
export type ModelInfo =
  | { state: "loading" }
  | { state: "failed" }
  | { state: "none" }
  | { state: "ready"; model: Model };

/** The comparison model the service would use (the first calibrated, non-mock profile, else the
 *  mock), from GET /v1/models. A failure or an empty list gates the runs that need one. */
export function useComparisonModel(): [ModelInfo, () => void] {
  const [info, setInfo] = useState<ModelInfo>({ state: "loading" });
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let live = true;
    setInfo({ state: "loading" });
    api
      .listModels()
      .then((r) => {
        if (!live) return;
        const list = r.models;
        const pick = list.find((m) => !m.is_mock) ?? list[0];
        setInfo(pick ? { state: "ready", model: pick } : { state: "none" });
      })
      .catch(() => live && setInfo({ state: "failed" }));
    return () => {
      live = false;
    };
  }, [again]);
  return [info, useCallback(() => setAgain((n) => n + 1), [])];
}

/** Why a run that needs a comparison model cannot start, or null. A mock model may run (no
 *  decisions, wiring checks only), so it is not gated; RunFacts says what it is. */
export function modelGate(info: ModelInfo): string | null {
  if (info.state === "loading") return "Checking the installed models…";
  if (info.state === "failed") return "The installed models could not be read. Is the Ryuzaki service running?";
  if (info.state === "none") return "No comparison model is installed. Descriptive measurements still work.";
  return null;
}

function modelNote(m: Model): string {
  if (m.is_mock) return "Mock: no decisions, wiring checks only";
  return m.calibrated ? "Calibrated, available" : "Available, uncalibrated";
}

function ModelText({ info, onRetry }: { info: ModelInfo; onRetry?: () => void }) {
  if (info.state === "loading") return <span className={k.tone} data-tone="muted">Checking…</span>;
  if (info.state === "failed")
    return (
      <>
        <span className={k.tone} data-tone="danger">Could not read the models</span>
        {onRetry && (
          <small>
            <button type="button" className={k.linkBtn} onClick={onRetry}>
              Try again
            </button>
          </small>
        )}
      </>
    );
  if (info.state === "none")
    return (
      <>
        <span className={k.tone} data-tone="danger">None installed</span>
        <small>
          <a href="/settings/models">Settings &gt; Models</a>
        </small>
      </>
    );
  const m = info.model;
  return (
    <>
      <span data-model={m.model_profile}>
        {m.model_profile}
        {m.model_version ? ` ${m.model_version}` : ""}
      </span>
      <small>{modelNote(m)}</small>
    </>
  );
}

// ---------------------------------------------------------------- run facts

/** The case scope as this module applies it, in words. */
export function scopeText(def: ModuleDef, scope: CaseScope, accounts: ScopeAccount[] | undefined): { applied: string; notApplied: string } {
  const check = scopeCheck(def, scope);
  const parts: string[] = [];
  for (const f of check.applied) {
    if (f === "exhibits") parts.push(scope.fileIds.join(", "));
    else if (f === "accounts") {
      const names = scope.accountRefs.map((r) => accounts?.find((a) => a.ref === r)?.label ?? "an account");
      parts.push(names.length > 2 ? `${names.length} accounts` : names.join(", "));
    } else if (f === "range") parts.push(`${scope.from || "start"} to ${scope.to || "end"}`);
    else if (f === "timePolicy") parts.push("assumed times included");
    else if (f === "displayZone") parts.push(`shown in ${scope.tz}`);
    else if (f === "evidenceTypes") parts.push(scope.kinds.join(", "));
  }
  const emptyScope = def.scopeFields.length ? "Whole case" : "Not scoped: the inputs below";
  return {
    applied: parts.length ? parts.join(" · ") : emptyScope,
    notApplied: check.notApplied.length ? `Not applied: ${check.notApplied.map((n) => SCOPE_FIELD_TEXT[n.field]).join(", ")}` : "",
  };
}

export type RunStatus = { text: ReactNode; tone?: "ok" | "warn" | "danger" | "muted"; note?: ReactNode };

/** Scope, inputs, status, model and validation of a module's run, above its results. */
export function RunFacts({
  def,
  scope,
  inputs,
  run,
  model,
  onModelRetry,
}: {
  def: ModuleDef;
  /** Override the scope line (modules not driven by the case scope). */
  scope?: ReactNode;
  inputs: ReactNode;
  run: RunStatus;
  /** Required when the module declares a model. */
  model?: ModelInfo;
  onModelRetry?: () => void;
}) {
  // Outside a case (the stand-alone bench) there is no case scope: `scope` says what applies.
  const w = useContext(WorkspaceContext);
  const s = w ? scopeText(def, w.loc.scope, w.accounts?.list) : { applied: "Files on this bench", notApplied: "" };
  return (
    <dl className={k.runFacts} aria-label="This run" data-testid="run-facts">
      <div>
        <dt>Scope</dt>
        <dd>
          {scope ?? s.applied}
          {!scope && s.notApplied && <small>{s.notApplied}</small>}
        </dd>
      </div>
      <div>
        <dt>Inputs</dt>
        <dd>{inputs}</dd>
      </div>
      <div>
        <dt>Status</dt>
        <dd data-testid="run-status">
          <span className={k.tone} data-tone={run.tone}>
            {run.text}
          </span>
          {run.note && <small>{run.note}</small>}
        </dd>
      </div>
      <div>
        <dt>Model</dt>
        <dd data-testid="run-model">
          {def.model && model && <ModelText info={model} onRetry={onModelRetry} />}
          {def.model && !model && (
            <span className={k.tone} data-tone="muted">
              Named by the specification
            </span>
          )}
          {!def.model && (
            <>
              None needed
              <small>No model is used: available without one</small>
            </>
          )}
        </dd>
      </div>
      <div>
        <dt>Validation</dt>
        <dd>
          <StatusLabel status={def.status.kind} />
          <small>{def.status.gate ?? (def.status.kind === "descriptive" ? "Counts and ratios; no inference." : "")}</small>
        </dd>
      </div>
    </dl>
  );
}

// ---------------------------------------------------------------- load states

/** Loading, stale (409), expired, unavailable and error states of a module load, in plain words
 *  (data-state hooks as before). `slow`: why a long read is expected. */
export function LoadState<T>({ state, what, onRetry, slow }: { state: Load<T>; what: string; onRetry: () => void; slow?: string }) {
  const { refresh } = useWorkspace();
  if (state.kind === "loading") return <Progress slow={slow} updating={!!state.prev} />;
  if (state.kind === "expired")
    return (
      <AvailabilityState kind="unavailable" title="This case is no longer available." data-state="expired">
        It was deleted or its retention period ended.
      </AvailabilityState>
    );
  if (state.kind === "stale")
    return (
      <AvailabilityState
        kind="insufficient"
        title={`The exhibits changed since this ${what} was read.`}
        action={{ label: "Read the current exhibits", onClick: () => void refresh() }}
        data-state="stale"
        role="alert"
      >
        Nothing from the earlier reading is mixed with the new one.
      </AvailabilityState>
    );
  if (state.kind === "unavailable")
    return (
      <AvailabilityState kind="unavailable" title="No selected exhibit can be read." data-state="unavailable" role="alert">
        {state.message}
      </AvailabilityState>
    );
  if (state.kind === "error")
    return (
      <AvailabilityState kind="error" title={`The ${what} could not be read.`} action={{ label: "Try again", onClick: onRetry }} data-state="error">
        {state.message}
      </AvailabilityState>
    );
  return null;
}

function Progress({ slow, updating }: { slow?: string; updating: boolean }) {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const t0 = Date.now();
    const id = window.setInterval(() => setSecs(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, []);
  const late = secs >= 2 ? ` ${secs} s${slow ? ` · ${slow}` : ""}` : "";
  if (updating)
    return (
      <p className={k.sub} data-state="updating" role="status">
        Updating…{late}
      </p>
    );
  return <AvailabilityState kind="loading" inline title={`Reading the exhibits…${late}`} data-state="loading" />;
}

const SOURCE_PROBLEM: Record<string, string> = {
  source_missing: "is missing",
  source_inaccessible: "can’t be opened",
  source_changed: "changed on disk since it was added",
  source_unreadable: "can’t be read",
};

/** Exhibits a result could not read: the rest is shown. */
export function PartialSources({ sources }: { sources: EvidenceSourceStatus[] | undefined }) {
  const bad = (sources ?? []).filter((s) => s.status === "unavailable");
  if (!bad.length) return null;
  return (
    <AvailabilityState kind="insufficient" inline title="Showing the other exhibits only." data-state="partial" role="alert">
      {bad.map((s) => `${s.file_id} ${SOURCE_PROBLEM[s.reason ?? ""] ?? "can’t be read"}`).join("; ")}.
    </AvailabilityState>
  );
}

const POLICY: Record<string, string> = {
  explicit_only: "Explicit times only",
  explicit_and_assumed: "Explicit and assumed times",
};
/** The time policy a result states it used. */
export const policyText = (label: string | undefined) => POLICY[label ?? ""] ?? "Time policy not stated";

/** A row of counts: value first in the DOM ("12Pairs"), shown under its label. */
export function Counts({ label, items }: { label: string; items: [string, ReactNode][] }) {
  return (
    <ol className={k.counts} aria-label={label}>
      {items.map(([name, v]) => (
        <li key={name}>
          <b>{v}</b>
          <span>{name}</span>
        </li>
      ))}
    </ol>
  );
}

/** Numbers as the service gave them: integers plain, others to `d` places; null is a dash. */
export function num(x: number | null | undefined, d = 3): string {
  if (x == null) return "–";
  return Number.isInteger(x) ? String(x) : x.toFixed(d);
}
