"use client";

// Event reconstruction moved to Analysis > Event reconstruction (#reconstruction). Inside the
// Timeline only this pointer remains: the inferred sequence is never part of the Timeline.
import { Button, HelpTip, Panel } from "@/components/ui";
import { excludesMessages } from "@/lib/caseScope";
import { useWorkspace } from "./workspace";

export function ReconstructionPanel() {
  const w = useWorkspace();
  if (!w.caseData.files.length || excludesMessages(w.loc.scope)) return null;
  return (
    <Panel
      title="Event reconstruction"
      titleId="recon-pointer-h"
      data-testid="reconstruction-pointer"
      help={
        <HelpTip title="Event reconstruction">
          Overlapping exports of one conversation reconciled into a partial, inferred sequence. It lives in Analysis and is never added to these counts.
        </HelpTip>
      }
      actions={
        <Button small icon="analysis" onClick={() => w.go({ tab: "reconstruction" }, true)}>
          Open in Analysis
        </Button>
      }
    />
  );
}
