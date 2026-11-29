import type { ReactNode } from "react";
import Link from "next/link";

/** Layout for the original compare flow (unchanged URLs: /, /compare, /demo/*). */
export default function ClassicLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <header className="site-header">
        <Link href="/">Ryuzaki</Link>
      </header>
      <main id="main" className="classic-main">{children}</main>
    </>
  );
}
