import { ReportView } from "@/components/ReportView";

export const metadata = { title: "Report — TextStyle" };

export default async function ReportPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;
  return (
    <>
      <h1>Comparison report</h1>
      <ReportView mode="live" jobId={decodeURIComponent(jobId)} />
    </>
  );
}
