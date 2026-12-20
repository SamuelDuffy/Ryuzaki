import { Suspense } from "react";
import { CrossCompare } from "@/components/search/CrossCompare";
import { ModuleFrame } from "@/components/shell/ModuleFrame";

export const metadata = {
  title: "Cross-compare · Ryuzaki",
  description: "Analysis > Authorship > Cross-compare: exploratory screening inside this case.",
};

export default async function CrossComparePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <ModuleFrame moduleId="cross-compare">
      <Suspense>
        <CrossCompare caseId={/^[0-9a-f]{32}$/.test(id) ? id : undefined} />
      </Suspense>
    </ModuleFrame>
  );
}
