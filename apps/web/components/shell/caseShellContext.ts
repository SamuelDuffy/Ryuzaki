"use client";

// Shell-only state shared with the case module host and migrated modules: intake (Add exhibit),
// the review session, the scope sidebar's open state, and the case's base path. The case,
// location, scope, selection and navigation are the Workspace context
// (components/cases/workspace.ts), which the shell provides to every module.
import { createContext, useContext, type ReactNode } from "react";
import type { ReviewSession } from "@/lib/api/reviewSession";

export type CaseShellState = {
  caseId: string;
  /** "/case/<id>" */
  base: string;
  adder: { control: ReactNode; panel: ReactNode };
  review: { active: ReviewSession | null; sessions: ReviewSession[]; loaded: boolean; reload: () => Promise<void> };
  sideOpen: boolean;
  setSideOpen: (fn: (x: boolean) => boolean) => void;
  /** The live note of the scope sidebar (set through Workspace.setNote). */
  note: string;
};

export const CaseShellContext = createContext<CaseShellState | null>(null);

export function useCaseShell(): CaseShellState {
  const c = useContext(CaseShellContext);
  if (!c) throw new Error("useCaseShell outside the case shell");
  return c;
}
