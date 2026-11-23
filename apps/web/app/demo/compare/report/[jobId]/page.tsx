import { ReportView } from "@/components/ReportView";

export const metadata = { title: "Demo report — TextStyle" };

export default async function DemoReportPage({ params }: { params: Promise<{ jobId: string }> }) {
  const { jobId } = await params;
  return (
    <>
      <h1>Comparison report (demo)</h1>
      <ReportView mode="demo" jobId={decodeURIComponent(jobId)} />
    </>
  );
}
