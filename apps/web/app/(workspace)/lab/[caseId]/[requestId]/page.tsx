import "@fontsource-variable/schibsted-grotesk";
import { LabRequest } from "@/components/lab/LabRequest";

export const metadata = {
  title: "Request · Ryuzaki",
  description: "One examination request: state, runs, retention and trail.",
};

export default async function LabRequestPage({
  params,
}: {
  params: Promise<{ caseId: string; requestId: string }>;
}) {
  const { caseId, requestId } = await params;
  return (
    <LabRequest
      caseId={/^[0-9a-f]{32}$/.test(caseId) ? caseId : ""}
      requestId={requestId}
    />
  );
}
