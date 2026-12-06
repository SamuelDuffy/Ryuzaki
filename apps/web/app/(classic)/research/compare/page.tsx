import { Suspense } from "react";
import { Compare } from "./Compare";

export const metadata = { title: "Compare · Ryuzaki research" };

/** W3-D comparisons: ?a=&b= two runs (compatibility + side by side) or ?cmp=<id> (paired deltas). */
export default function ComparePage() {
  return (
    <Suspense fallback={<p role="status">Loading…</p>}>
      <Compare />
    </Suspense>
  );
}
