"use client";

// Case > Reports > Integrity (FF13): this case's entries in the audit trail, its custody and
// lifecycle logs, its originals, saved-report checks and the offline package. Shared with
// Settings > Integrity (components/integrity/IntegrityPanels.tsx).
import { useWorkspace } from "@/components/cases/workspace";
import { IntegrityView } from "@/components/integrity/IntegrityPanels";

export default function IntegrityCaseView() {
  const w = useWorkspace();
  return <IntegrityView caseId={w.caseData.case_id} zone={w.loc.scope.tz} />;
}
