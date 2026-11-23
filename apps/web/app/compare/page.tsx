import Link from "next/link";
import { CompareFlow } from "@/components/CompareFlow";

export const metadata = { title: "Compare — TextStyle" };

export default function ComparePage() {
  return (
    <>
      <h1>Compare two collections</h1>
      <p className="hint">
        Uses the TextStyle API. To try the interface without uploading anything, switch to{" "}
        <Link href="/demo/compare">demo mode (synthetic fixtures)</Link>.
      </p>
      <CompareFlow mode="live" />
    </>
  );
}
