"use client";

// The workspace frame for a full-page (path route) module inside the case shell: the same
// breadcrumb row as hash modules, then the hosted page. The hosted page renders its own <main>.
import type { ReactNode } from "react";
import { moduleById } from "@/lib/modules/registry";
import { ModuleCrumbs } from "./ModuleHost";
import a from "./shell.module.css";

export function ModuleFrame({ moduleId, children }: { moduleId: string; children: ReactNode }) {
  const def = moduleById(moduleId);
  return (
    <div className={a.workspaceInner} data-module={moduleId} id="main" tabIndex={-1}>
      {def && <ModuleCrumbs def={def} />}
      {children}
    </div>
  );
}
