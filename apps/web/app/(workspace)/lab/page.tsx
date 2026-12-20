import { RequestsPage } from "@/components/processing/RequestsPage";

export const metadata = {
  title: "Requests · Processing · Ryuzaki",
  description: "Examination requests from every case, in queue order.",
};

export default function LabPage() {
  return <RequestsPage />;
}
