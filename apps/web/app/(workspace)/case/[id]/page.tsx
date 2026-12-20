import { ModuleHost } from "@/components/shell/ModuleHost";

export const metadata = {
  title: "Case · Ryuzaki",
  description: "One case: overview, evidence, timeline, connections, analysis, findings and reports.",
};

/** The hash modules of a case (#overview, #evidence, ...): the module host picks the view. */
export default function CasePage() {
  return <ModuleHost />;
}
