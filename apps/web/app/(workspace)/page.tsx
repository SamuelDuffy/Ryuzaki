import "@fontsource-variable/schibsted-grotesk";
import { CaseWorkspace } from "@/components/workspace/CaseWorkspace";

export const metadata = {
  title: "Case workspace · Ryuzaki",
  description: "The case workspace: the files of a case, their accounts, and comparisons between them.",
};

/** The main screen (F9): the case workspace. Without the local service it shows the synthetic demo case. */
export default function WorkspacePage() {
  return <CaseWorkspace />;
}
