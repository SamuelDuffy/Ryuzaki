"use client";

// Settings > Integrity (FF13): the deployment audit trail and every case's custody and lifecycle
// logs, verified by the service; saved reports, the portable package and what a pass proves.
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import { readPrefs } from "@/lib/prefs";
import { HelpTip } from "@/components/ui";
import { IntegrityView } from "@/components/integrity/IntegrityPanels";
import { Page } from "./SettingsPages";

export function IntegrityPage() {
  const [names, setNames] = useState<Record<string, string>>({});
  const [zone, setZone] = useState("UTC");
  useEffect(() => {
    setZone(readPrefs().zone);
    api
      .listCases()
      .then((cs) => setNames(Object.fromEntries(cs.map((c) => [c.case_id, c.name]))))
      .catch(() => setNames({}));
  }, []);
  return (
    <Page
      title="Integrity"
      description="Verify the hash-chained records of this installation: the audit trail, and each case's custody and lifecycle logs."
      help={
        <HelpTip title="Integrity">
          Each entry carries the SHA-256 of the entry before it, so an edited, removed or reordered entry breaks the chain. A pass is not a signature: see what it does and does not prove below.
        </HelpTip>
      }
      wide
    >
      <IntegrityView caseNames={names} zone={zone} />
    </Page>
  );
}
