import "@fontsource-variable/schibsted-grotesk";
import { ComparisonBench } from "@/components/workspace/ComparisonBench";

export const metadata = {
  title: "Comparison bench · Ryuzaki",
  description: "Questioned writing on the left, the known writer on the right, the evidence pool below.",
};

/** The comparison bench: one questioned account vs one known person (one or more linked accounts). */
export default function BenchPage() {
  return <ComparisonBench />;
}
