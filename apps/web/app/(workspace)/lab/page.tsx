import "@fontsource-variable/schibsted-grotesk";
import { LabQueue } from "@/components/lab/LabQueue";

export const metadata = {
  title: "Lab · Ryuzaki",
  description: "Examination requests from every case, in queue order.",
};

export default function LabPage() {
  return <LabQueue />;
}
