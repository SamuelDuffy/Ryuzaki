import { Suspense } from "react";
import { RunDashboard } from "./RunDashboard";

export const metadata = { title: "Run dashboard · Ryuzaki research" };

/** W3-D run dashboard (?id=<run_id>): committed artifacts of one run, read-only. */
export default function RunPage() {
  return (
    <Suspense fallback={<p role="status">Loading…</p>}>
      <RunDashboard />
    </Suspense>
  );
}
