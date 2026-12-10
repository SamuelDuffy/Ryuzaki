import type { ReactNode } from "react";
import "@fontsource-variable/schibsted-grotesk";
import { SiteNav } from "@/components/site/SiteNav";

/** Layout for the research pages and the original compare flow (/classic, /compare, /demo/*), under the shared site bar. */
export default function ClassicLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <SiteNav />
      <main id="main" className="classic-main">
        {children}
      </main>
    </>
  );
}
