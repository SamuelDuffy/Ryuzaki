import "@fontsource-variable/schibsted-grotesk";
import { WorkspaceReport } from "@/components/workspace/WorkspaceReport";

export const metadata = {
  title: "Comparison report · Ryuzaki",
  description: "The workspace view of one comparison's report.",
};

/** Exhibit ids (E1, E2, ...) only: anything else in the query is ignored. */
function exhibit(v: string | string[] | undefined): string | null {
  return typeof v === "string" && /^E\d{1,4}$/.test(v) ? v : null;
}

export default async function WorkspaceReportPage({
  params,
  searchParams,
}: {
  params: Promise<{ jobId: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { jobId } = await params;
  const q = await searchParams;
  return (
    <WorkspaceReport
      jobId={decodeURIComponent(jobId)}
      knownExhibit={exhibit(q.known)}
      questionedExhibit={exhibit(q.questioned)}
      caseId={typeof q.case === "string" && /^[0-9a-f]{32}$/.test(q.case) ? q.case : null}
    />
  );
}
