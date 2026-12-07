import "@fontsource-variable/schibsted-grotesk";
import { Suspense } from "react";
import { CrossCompare } from "@/components/search/CrossCompare";

export const metadata = {
  title: "Cross-compare · Ryuzaki",
  description: "Every account in one case file against every account in another.",
};

export default function CrossComparePage() {
  return (
    <Suspense>
      <CrossCompare />
    </Suspense>
  );
}
