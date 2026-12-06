import { Suspense } from "react";
import { ErrorExplorer } from "./ErrorExplorer";

export const metadata = { title: "Error explorer · Ryuzaki research" };

/** W3-E research page: committed run artifacts, read-only. Linked from the classic header only. */
export default function ErrorExplorerPage() {
  return (
    <Suspense fallback={<p role="status">Loading…</p>}>
      <ErrorExplorer />
    </Suspense>
  );
}
