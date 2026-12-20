import { Suspense, type ReactNode } from "react";
import { LegacyEntry } from "@/components/global/LegacyEntry";

/** /report/<job>?case=<id>: one comparison's report (its view belongs to the analysis lane). The
 *  entry bar places it in its case's Reports and leads back. */
export default function ReportLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <Suspense fallback={null}>
        <LegacyEntry />
      </Suspense>
      {children}
    </>
  );
}
