import "@fontsource-variable/schibsted-grotesk";
import { CaseWorkspace } from "@/components/workspace/CaseWorkspace";

export const metadata = {
  title: "Case workspace (mock) · Ryuzaki",
  description: "Clickable mock of the case workspace on a synthetic demo case.",
};

/** Design mock on synthetic data. Not wired to the API; Compare runs nothing. */
export default function WorkspaceMockPage() {
  return <CaseWorkspace />;
}
