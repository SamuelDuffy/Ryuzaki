import type { ReactNode } from "react";
import Link from "next/link";

/** Layout for the original compare flow (/classic, /compare, /demo/*). The case workspace at / is the main screen (F9). */
export default function ClassicLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <header className="site-header">
        {/* A named landmark for the two site links; <nav> is a plain block, so the look is unchanged. */}
        <nav aria-label="Site">
          <Link href="/">Ryuzaki</Link> <Link href="/classic">Classic compare</Link>
        </nav>
      </header>
      <main id="main" className="classic-main">{children}</main>
    </>
  );
}
