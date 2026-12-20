"use client";

// Existing implementations hosted unchanged inside the case shell, one default-export view per
// module (the registry lazy-loads them). Each wrapper only adapts the shell's workspace context
// to the panel's props. Module agents replace these with migrated views.
import { useWorkspace } from "@/components/cases/workspace";
import { EvidencePanel } from "@/components/cases/EvidencePanel";
import { HypothesesPanel } from "@/components/cases/HypothesesPanel";
import { AcquisitionsPanel } from "@/components/cases/AcquisitionsPanel";
import { ObjectionsPanel } from "@/components/cases/ObjectionsPanel";

export const Evidence = () => <EvidencePanel />;

export function Hypotheses() {
  const w = useWorkspace();
  return <HypothesesPanel caseId={w.caseData.case_id} />;
}
export function Acquisitions() {
  const w = useWorkspace();
  return <AcquisitionsPanel caseId={w.caseData.case_id} />;
}
export function Objections() {
  const w = useWorkspace();
  return <ObjectionsPanel caseId={w.caseData.case_id} loc={w.loc} go={w.go} />;
}
