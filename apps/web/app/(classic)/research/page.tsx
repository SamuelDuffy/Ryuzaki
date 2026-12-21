import Link from "next/link";
import { Workbench } from "./Workbench";

export const metadata = { title: "Research workbench · Ryuzaki" };

/** W3-D research workbench: run registry and paired comparisons, read-only. */
export default function WorkbenchPage() {
  return (
    <>
      <Workbench />
      <p className="hint">
        <Link href="/research/errors">Error explorer</Link>: where the model went wrong on validation pairs.{" "}
        <Link href="/research/precedents">Precedents</Link>: published decisions held locally, for research and citation.
      </p>
      <p className="hint">
        <Link href="/research/failures">Method failures</Link>: documented failures and null results from a local
        reference corpus, with independence labels.
      </p>
      <p className="hint">
        <Link href="/research/fusion">Evidence-channel fusion</Link>: lexical only against lexical with timing and reply
        structure, from the exploratory Phase 07 results (experimental, release gate not met).
      </p>
    </>
  );
}
