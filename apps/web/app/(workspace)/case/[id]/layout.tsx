import type { ReactNode } from "react";
import { CaseShell } from "@/components/shell/CaseShell";

/** The case shell stays mounted across /case/<id> (hash modules) and its full-page modes
 *  (/case/<id>/compare, /case/<id>/cross-compare). */
export default async function CaseLayout({ children, params }: { children: ReactNode; params: Promise<{ id: string }> }) {
  const { id } = await params;
  const caseId = /^[0-9a-f]{32}$/.test(id) ? id : "";
  return (
    <CaseShell key={caseId} caseId={caseId}>
      {children}
    </CaseShell>
  );
}
