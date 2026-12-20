"use client";

// Renders the module the case location names (registry), inside the workspace: a breadcrumb
// row (section, module, status, help, and any scope field the module does not apply), the scope
// sidebar for modules that read the shared scope, and the module's view (lazy). A module whose
// evidence the type filter excludes shows that state and the recovery action instead.
import { lazy, Suspense, useMemo, type ComponentType, type LazyExoticComponent } from "react";
import { MODULES, moduleById, moduleForLocation, sectionOf } from "@/lib/modules/registry";
import { excludedByTypes, scopeCheck, SCOPE_FIELD_TEXT, type ModuleDef } from "@/lib/modules/types";
import { useWorkspace } from "@/components/cases/workspace";
import { ScopeSidebar } from "@/components/cases/ScopeSidebar";
import { SearchFacets } from "@/components/cases/SearchFacets";
import { ReviewFacets } from "@/components/cases/ReviewFacets";
import { MentionFacets } from "@/components/cases/MentionFacets";
import { FileCheckFacets } from "@/components/cases/FileChecks";
import m from "@/components/cases/modules.module.css";
import { HelpTip } from "@/components/ui/HelpTip";
import { StatusLabel } from "@/components/ui/primitives";
import { AvailabilityState } from "@/components/ui/States";
import { SelectionInspector } from "@/components/case/inspector/SelectionInspector";
import { useCaseShell } from "./caseShellContext";
import a from "./shell.module.css";

const KIND_PLURAL: Record<string, string> = {
  message: "messages",
  record: "records",
  image: "images",
  document: "documents",
  video: "videos",
  audio: "audio",
  unsupported: "unsupported files",
};
const readsText = (def: ModuleDef) =>
  def.evidenceTypes
    .filter((t) => t !== "case")
    .map((t) => KIND_PLURAL[t] ?? t)
    .join(", ");

const views = new Map<string, LazyExoticComponent<ComponentType>>();
function viewOf(def: ModuleDef) {
  let v = views.get(def.id);
  if (!v && def.view) {
    v = lazy(def.view);
    views.set(def.id, v);
  }
  return v ?? null;
}

/** The breadcrumb row every module shows: Section / Module, status, help, scope effect. */
export function ModuleCrumbs({ def }: { def: ModuleDef }) {
  const w = useWorkspace();
  const check = scopeCheck(def, w.loc.scope);
  const parent = def.parent ? moduleById(def.parent) : null;
  return (
    <div className={a.crumbs} data-testid="module-crumbs">
      <span>{sectionOf(def.section).label}</span>
      {parent && (
        <>
          <span aria-hidden="true">/</span>
          <span>{parent.label}</span>
        </>
      )}
      {def.nav !== "section" && (
        <>
          <span aria-hidden="true">/</span>
          <b>{def.label}</b>
        </>
      )}
      <StatusLabel status={def.status.kind} />
      <HelpTip title={def.label}>
        {def.help}
        {def.status.gate ? ` ${def.status.gate}` : ""}
      </HelpTip>
      {check.notApplied.length > 0 && (
        <span className={a.crumbNote} data-testid="scope-not-applied">
          Not applied here: {check.notApplied.map((n) => SCOPE_FIELD_TEXT[n.field]).join(", ")}
        </span>
      )}
    </div>
  );
}

export function ModuleHost() {
  const w = useWorkspace();
  const shell = useCaseShell();
  const def = moduleForLocation(w.loc);
  // A view of another module (Evidence > Media is Evidence with vw=gallery) renders its host.
  const host = def.view ? def : (MODULES.find((m) => m.view && m.destination.kind === "hash" && m.destination.tab === w.loc.tab) ?? def);
  const View = useMemo(() => viewOf(host), [host]);
  const excluded = excludedByTypes(host, w.loc.scope);

  let body = (
    <AvailabilityState
      kind="insufficient"
      title={`This view reads ${readsText(host)}; the type filter excludes them.`}
      action={{ label: "Show every type", onClick: () => w.go({ scope: { kinds: [] } }) }}
      data-state="messages-excluded"
    >
      Clear the evidence-type filter to see {host.label} again.
    </AvailabilityState>
  );
  if (!excluded)
    body = View ? (
      <Suspense fallback={<p className={a.crumbNote}>Loading {def.label}…</p>}>
        <View />
      </Suspense>
    ) : (
      <AvailabilityState kind="unavailable" title={`${def.label} has no view`} />
    );

  return (
    <main id="main" className={a.workspaceInner} data-module={def.id} aria-label={def.label}>
      <ModuleCrumbs def={def} />
      {/* The shared selection (m/x) beside any module that does not show it itself. */}
      {!host.ownInspector && <SelectionInspector />}
      {host.scopeSidebar ? (
        <div className={shell.sideOpen ? m.layout : `${m.layout} ${m.layoutClosed}`}>
          <ScopeSidebar
            add={shell.review.active ? undefined : shell.adder.control}
            sections={
              <>
                <SearchFacets />
                <ReviewFacets />
                <MentionFacets />
                <FileCheckFacets />
              </>
            }
            open={shell.sideOpen}
            onToggle={() => shell.setSideOpen((x) => !x)}
          />
          <div className={a.hostMain} id={`tabpanel-${w.loc.tab}`}>
            {shell.adder.panel}
            <p className={m.live} role="status" aria-live="polite">
              {shell.note}
            </p>
            {body}
          </div>
        </div>
      ) : (
        <div className={a.hostMain}>
          {shell.adder.panel}
          {body}
        </div>
      )}
    </main>
  );
}

