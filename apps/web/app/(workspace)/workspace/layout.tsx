import { Suspense, type ReactNode } from "react";
import { LegacyEntry } from "@/components/global/LegacyEntry";

/** /workspace?case=<id>: the detailed case record, kept until Overview and Findings restore its
 *  notes, links and history. The entry bar places it in its case and leads back. */
export default function WorkspaceLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <Suspense fallback={null}>
        <LegacyEntry />
      </Suspense>
      {children}
    </>
  );
}
