import { CompareFlow } from "@/components/CompareFlow";

export const metadata = { title: "Demo compare — TextStyle" };

export default function DemoComparePage() {
  return (
    <>
      <h1>Compare two collections (demo)</h1>
      <CompareFlow mode="demo" />
    </>
  );
}
