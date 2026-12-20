import type { ReactNode } from "react";
import { ProcessingFrame } from "@/components/global/frames";

/** Processing: requests, runs and the intake queue of every case, beside one navigation. */
export default function ProcessingLayout({ children }: { children: ReactNode }) {
  return <ProcessingFrame>{children}</ProcessingFrame>;
}
