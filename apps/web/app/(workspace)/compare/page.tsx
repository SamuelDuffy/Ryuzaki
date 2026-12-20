import "@fontsource-variable/schibsted-grotesk";
import { ComparisonBench } from "@/components/workspace/ComparisonBench";

export const metadata = {
  title: "Compare outside a case · Ryuzaki",
  description: "Questioned writing on the left, the known writer on the right, the evidence pool below. Nothing is saved to a case.",
};

/** The stand-alone bench (formerly the home page without ?case=). Case work happens in a case's
 *  Analysis > Authorship > Compare. */
export default function StandaloneComparePage() {
  return <ComparisonBench caseId={null} preset={null} specRef={null} />;
}
