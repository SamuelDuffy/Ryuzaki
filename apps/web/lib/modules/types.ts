// The case module registry's contract. A module is one destination inside a case (a section's
// view, an analysis method, a findings tool) or a context tool reached from a selection. The
// shell generates navigation from the registry; a module whose `destination` is missing or not
// available is not listed. Add a module by adding one entry to registry.ts: navigation, the
// Analysis index, shortcuts and the scope check pick it up.
import type { ComponentType } from "react";
import type { ArtifactKindParam, CaseParams, CaseScope, CaseTab } from "@/lib/caseScope";

export type SectionId = "overview" | "evidence" | "timeline" | "connections" | "analysis" | "findings" | "reports";

export type ValidationStatus = "validated" | "descriptive" | "experimental";

/** Evidence a module reads: artifact kinds, or the case record itself (hypotheses, reports). */
export type EvidenceType = ArtifactKindParam | "case";

/** Shared scope fields (lib/caseScope.ts) a module can apply. */
export type ScopeField = "exhibits" | "accounts" | "range" | "displayZone" | "timePolicy" | "evidenceTypes" | "coverage";

export const SCOPE_FIELD_TEXT: Record<ScopeField, string> = {
  exhibits: "exhibits",
  accounts: "accounts",
  range: "date range",
  displayZone: "display time zone",
  timePolicy: "assumed-time policy",
  evidenceTypes: "evidence types",
  coverage: "declared export coverage",
};

/** An action offered on a selection (SelectionBar, inspector). */
export type ContextAction = {
  id: string;
  label: string;
  /** Evidence the selection must consist of. */
  appliesTo: EvidenceType[];
  /** Selection size it needs (inclusive). */
  min: number;
  max: number;
};

export type Destination =
  /** A hash module of /case/<id>: the shell renders `view` in the workspace. */
  | { kind: "hash"; tab: CaseTab; params?: CaseParams }
  /** A path route under /case/<id> (full-page modes: Compare, Cross-compare). */
  | { kind: "route"; path: string }
  /** A page outside the case layout that still takes the case (legacy workspace, report). */
  | { kind: "link"; href: (caseId: string) => string }
  /** A tool inside another module (an inspector section, a toolbar action, a timeline part):
   *  no page of its own. `host` is that module's id, `where` says how to reach it. */
  | { kind: "within"; host: string; where: string };

export type ModuleView = ComponentType;

export type ModuleDef = {
  /** Stable id. For hash modules it is the URL hash tab. */
  id: string;
  section: SectionId;
  label: string;
  /** Nested under another module in the nav (Authorship > Compare). */
  parent?: string;
  /** One line: what it does. Used in the nav title, the Analysis index and help. */
  summary: string;
  /** Contextual help: what it does, what it never concludes, where its inputs come from. */
  help: string;
  destination: Destination;
  /** Lazy view for hash modules (code split per module). */
  view?: () => Promise<{ default: ModuleView }>;
  evidenceTypes: EvidenceType[];
  /** Inputs the examiner provides, in plain words. */
  requiredInputs: string[];
  /** Scope fields the module applies; the rest are named as not applied before it runs. */
  scopeFields: ScopeField[];
  contextActions: ContextAction[];
  status: { kind: ValidationStatus; /** Required for experimental: the gate not yet met. */ gate?: string };
  /** The installed model a run needs (GET /v1/models). Absent: the method uses no model, so it
   *  stays available in a model-free deployment. Runs needing an unavailable model are gated. */
  model?: { kind: "comparison"; why: string };
  results: { reportable: boolean; exportable: boolean; note: string };
  /** Module URL keys (patterns live in lib/caseScope.ts PARAMS). */
  stateKeys: string[];
  /** Show the shared scope sidebar (filters column) beside the view. */
  scopeSidebar: boolean;
  /** false = registered but not listed: no working destination yet (say why). */
  available: true | { reason: string };
  /** Keyboard shortcut to open it ("g e"). */
  shortcut?: string;
  /** "section": the landing of its section (the section row links to it); "child": a row under
   *  its section (or under `parent`); "none": not in the nav (context tools, unavailable). */
  nav: "section" | "child" | "none";
  /** Where the module's tests live. */
  specs: string[];
  /** The module shows the shared selection (`m`/`x`) in its own inspector content. Otherwise
   *  the shell's selection inspector shows it beside the module's view (redesign-inspector). */
  ownInspector?: boolean;
};

export type ScopeCheck = { applied: ScopeField[]; notApplied: { field: ScopeField; why: string }[] };

/** What a module does with the current scope: which active fields it applies and which it cannot
 *  (named, so the examiner sees the effective scope before running). */
export function scopeCheck(def: ModuleDef, scope: CaseScope): ScopeCheck {
  const active: ScopeField[] = [];
  if (scope.fileIds.length) active.push("exhibits");
  if (scope.accountRefs.length) active.push("accounts");
  if (scope.from || scope.to) active.push("range");
  if (scope.tz !== "UTC") active.push("displayZone");
  if (scope.assumed) active.push("timePolicy");
  if (scope.kinds.length) active.push("evidenceTypes");
  if (scope.coverage.length) active.push("coverage");
  return {
    applied: active.filter((f) => def.scopeFields.includes(f)),
    notApplied: active
      .filter((f) => !def.scopeFields.includes(f))
      .map((field) => ({ field, why: `${def.label} does not read the ${SCOPE_FIELD_TEXT[field]}` })),
  };
}

/** The module's own URL keys from the location params (validated by lib/caseScope.ts). */
export function moduleState(def: ModuleDef, params: CaseParams): Record<string, string> {
  const out: Record<string, string> = {};
  for (const k of def.stateKeys) {
    const v = params[k];
    if (v) out[k] = v;
  }
  return out;
}

/** True when the scope's evidence types leave the module nothing to read. */
export function excludedByTypes(def: ModuleDef, scope: CaseScope): boolean {
  if (!scope.kinds.length) return false;
  const reads = def.evidenceTypes.filter((t) => t !== "case");
  return reads.length > 0 && !reads.some((t) => (scope.kinds as string[]).includes(t));
}
