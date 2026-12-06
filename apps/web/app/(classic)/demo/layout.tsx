import type { ReactNode } from "react";
import Link from "next/link";
import { DemoBadge } from "@/components/DemoBadge";

/** Every /demo/* screen renders the DEMO FIXTURE badge. */
export default function DemoLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <DemoBadge />
      <p className="hint">
        <Link href="/compare">Leave demo mode</Link>
      </p>
      {children}
    </>
  );
}
