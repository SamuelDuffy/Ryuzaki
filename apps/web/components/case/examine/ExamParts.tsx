"use client";

// Pieces shared by the analysis-media lane's modules (Multimedia examination, Event
// reconstruction, Clock reconciliation, Fragility), so every one has the same layout:
//   1. the outlined ExperimentalNotice with the method's unmet gate (from the registry entry);
//   2. a Setup panel: the examiner's declarations as one consistent form (DeclForm);
//   3. Results panels with labelled tables;
//   4. the selected row's source in the shell inspector.
// The load states map onto AvailabilityState. Nothing here reads message text.
import type { FormEvent, ReactNode } from "react";
import { useWorkspace, type Load } from "@/components/cases/workspace";
import { AvailabilityState, ExperimentalNotice } from "@/components/ui";
import { moduleById } from "@/lib/modules/registry";
import x from "./exam.module.css";

/** The module's own outlined EXPERIMENTAL notice, with the gate sentence from its registry entry
 *  (one source for the crumbs' help and the notice). `children`: what is kept apart. */
export function ModuleNotice({ id, children }: { id: string; children?: ReactNode }) {
  const def = moduleById(id);
  if (!def || def.status.kind !== "experimental" || !def.status.gate) return null;
  return (
    <ExperimentalNotice gate={def.status.gate} data-testid={`${id}-notice`}>
      {children}
    </ExperimentalNotice>
  );
}

/** A vertical stack of panels; the module's container (container queries key off it). */
export function ExamPage({ children, testId }: { children: ReactNode; testId?: string }) {
  return (
    <div className={x.page} data-testid={testId}>
      {children}
    </div>
  );
}

/** A module load in plain words (loading, stale, expired, unavailable, error), or nothing. */
export function LoadState<T>({ state, what, onRetry }: { state: Load<T>; what: string; onRetry: () => void }) {
  const { refresh } = useWorkspace();
  if (state.kind === "loading")
    return state.prev ? null : <AvailabilityState kind="loading" title={`Reading the ${what}…`} inline data-state="loading" />;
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
      >
        Nothing from the earlier reading is mixed with the new one.
      </AvailabilityState>
    );
  if (state.kind === "unavailable")
    return (
      <AvailabilityState kind="unavailable" title="No selected exhibit can be read." data-state="unavailable">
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

/** The one form for an examiner declaration: labelled fields in a grid, grouped by fieldset,
 *  a note on what the declaration means, and the actions row (primary action first). */
export function DeclForm({
  label,
  onSubmit,
  children,
  actions,
  note,
  testId,
}: {
  label: string;
  onSubmit: () => void;
  children: ReactNode;
  actions: ReactNode;
  note?: ReactNode;
  testId?: string;
}) {
  return (
    <form
      className={x.form}
      aria-label={label}
      data-testid={testId}
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      {children}
      {note && <p className={x.formNote}>{note}</p>}
      <div className={x.formActions}>{actions}</div>
    </form>
  );
}

/** A group of fields inside a DeclForm, with its legend. */
export function FieldGroup({ legend, children }: { legend?: string; children: ReactNode }) {
  return (
    <fieldset className={x.group}>
      {legend && <legend className={x.legend}>{legend}</legend>}
      <div className={x.fields}>{children}</div>
    </fieldset>
  );
}

/** One labelled control. The label wraps the control so its accessible name is the label. */
export function Field({ label, hint, children, wide }: { label: string; hint?: string; children: ReactNode; wide?: boolean }) {
  return (
    <label className={wide ? `${x.field} ${x.wide}` : x.field}>
      <span className={x.fieldLabel}>{label}</span>
      {children}
      {hint && <span className={x.hint}>{hint}</span>}
    </label>
  );
}

/** A count line under a form (anchors, points, rows declared). */
export function Tally({ children, testId }: { children: ReactNode; testId?: string }) {
  return (
    <span className={x.tally} data-testid={testId}>
      {children}
    </span>
  );
}

/** A status line for an action's outcome (recorded, saved, exported). */
export function Note({ children }: { children: ReactNode }) {
  return (
    <p className={x.note} role="status" aria-live="polite">
      {children}
    </p>
  );
}

export function ErrorLine({ children }: { children: ReactNode }) {
  if (!children) return null;
  return (
    <p className={x.error} role="alert">
      {children}
    </p>
  );
}

/** The INCONCLUSIVE outcome: the method declined to answer, with why. */
export function Inconclusive({ children, testId }: { children: ReactNode; testId?: string }) {
  return (
    <div className={x.inconclusive} data-testid={testId} role="status">
      <b>Inconclusive</b>
      <span>{children}</span>
    </div>
  );
}

/** Ids and counts in one quiet line (result id, snapshot, model). */
export function Provenance({ items }: { items: [string, ReactNode][] }) {
  return (
    <p className={x.prov}>
      {items.map(([k, v]) => (
        <span key={k}>
          <span className={x.provKey}>{k}</span> {v}
        </span>
      ))}
    </p>
  );
}

export const inputClass = x.input;
export const examClass = x;

/** Save a blob as a download (exports built by the API). */
export function saveBlob(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
