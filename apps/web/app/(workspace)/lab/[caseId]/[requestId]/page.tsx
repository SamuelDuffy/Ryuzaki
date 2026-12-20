import { RequestPage } from "@/components/processing/RequestPage";

export const metadata = {
  title: "Request · Processing · Ryuzaki",
  description: "One examination request: state, runs, retention and trail.",
};

export default async function LabRequestPage({ params }: { params: Promise<{ caseId: string; requestId: string }> }) {
  const { caseId, requestId } = await params;
  return <RequestPage caseId={/^[0-9a-f]{32}$/.test(caseId) ? caseId : ""} requestId={requestId} />;
}
