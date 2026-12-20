import { JobsPage } from "@/components/processing/JobsPage";

export const metadata = { title: "Jobs · Processing · Ryuzaki", description: "Every intake batch and lab run: status, attempts and timings." };

export default function LabJobsPage() {
  return <JobsPage />;
}
