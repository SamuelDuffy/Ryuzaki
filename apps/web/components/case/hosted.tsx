"use client";

// Existing implementations hosted unchanged inside the case shell, one default-export view per
// module (the registry lazy-loads them). Each wrapper only adapts the shell's workspace context
// to the panel's props. Module agents replace these with migrated views.
import { useCallback } from "react";
import { useWorkspace } from "@/components/cases/workspace";
import { publishClockLane, type ClockLane } from "@/lib/clockLane";
import { EvidencePanel } from "@/components/cases/EvidencePanel";
import { CommunicationsPanel } from "@/components/cases/CommunicationsPanel";
import { ReusePanel } from "@/components/cases/ReusePanel";
import { WritingFeaturesPanel } from "@/components/cases/WritingFeaturesPanel";
import { StyleChangePanel } from "@/components/cases/StyleChangePanel";
import { ReconstructionPanel } from "@/components/cases/ReconstructionPanel";
import { ClocksPanel } from "@/components/cases/ClocksPanel";
import { HypothesesPanel } from "@/components/cases/HypothesesPanel";
import { AcquisitionsPanel } from "@/components/cases/AcquisitionsPanel";
import { ObjectionsPanel } from "@/components/cases/ObjectionsPanel";
import { FragilityPanel } from "@/components/cases/FragilityPanel";
import { InvestigationPanel } from "@/components/cases/InvestigationPanel";
import { LeadReviewPanel } from "@/components/cases/LeadReviewPanel";
import { DependenciesPanel } from "@/components/cases/DependenciesPanel";
import { CorrelationPoolPanel } from "@/components/cases/CorrelationPoolPanel";

export const Evidence = () => <EvidencePanel />;
export const Communications = () => <CommunicationsPanel />;
export const Reuse = () => <ReusePanel />;
export const Writing = () => <WritingFeaturesPanel />;
export const Style = () => <StyleChangePanel />;
export const Reconstruction = () => <ReconstructionPanel />;
export function Clocks() {
  // The lane this panel draws is handed to the Timeline (lib/clockLane.ts), which no longer hosts it.
  const w = useWorkspace();
  const id = w.caseData.case_id;
  const onResult = useCallback((lane: ClockLane | null) => publishClockLane(id, lane), [id]);
  return <ClocksPanel onResult={onResult} />;
}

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
export function Fragility() {
  const w = useWorkspace();
  return <FragilityPanel caseId={w.caseData.case_id} messageFiles={w.caseData.files.map((f) => f.file_id)} go={w.go} />;
}
export function Leads() {
  const w = useWorkspace();
  return (
    <>
      <InvestigationPanel caseId={w.caseData.case_id} go={w.go} />
      <LeadReviewPanel caseId={w.caseData.case_id} loc={w.loc} go={w.go} />
    </>
  );
}
export function Dependencies() {
  const w = useWorkspace();
  return (
    <DependenciesPanel
      caseId={w.caseData.case_id}
      reloadKey={`${w.epoch}:${w.caseData.files.length}:${w.manifest?.snapshot.snapshot_id ?? ""}`}
      go={w.go}
    />
  );
}
export function Pool() {
  const w = useWorkspace();
  return <CorrelationPoolPanel caseId={w.caseData.case_id} />;
}
