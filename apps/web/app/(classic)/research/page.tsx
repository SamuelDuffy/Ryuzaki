import Link from "next/link";
import { Workbench } from "./Workbench";

export const metadata = { title: "Research workbench · Ryuzaki" };

/** W3-D research workbench: run registry and paired comparisons, read-only. */
export default function WorkbenchPage() {
  return (
    <>
      <Workbench />
      <p className="hint">
        <Link href="/research/errors">Error explorer</Link>: where the model went wrong on validation pairs.
      </p>
      <p className="hint">
        <Link href="/research/failures">Method failures</Link>: documented failures and null results from a local
        reference corpus, with independence labels.
      </p>
    </>
  );
}
