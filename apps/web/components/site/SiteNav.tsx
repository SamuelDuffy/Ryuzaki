"use client";

// The one top bar shared by every page: Compare (the bench, home), Cases, Lab, Research, About.
import Link from "next/link";
import { usePathname } from "next/navigation";
import n from "./SiteNav.module.css";

const LINKS = [
  { href: "/", label: "Compare", match: (p: string) => p === "/" },
  { href: "/search", label: "Cross-compare", match: (p: string) => p.startsWith("/search") },
  { href: "/case", label: "Cases", match: (p: string) => p.startsWith("/case") || p.startsWith("/workspace") || p.startsWith("/report") },
  { href: "/lab", label: "Lab", match: (p: string) => p.startsWith("/lab") },
  { href: "/research", label: "Research", match: (p: string) => p.startsWith("/research") },
  { href: "/about", label: "About", match: (p: string) => p.startsWith("/about") },
];

export function SiteNav() {
  const path = usePathname();
  return (
    <header className={n.bar}>
      <Link href="/" className={n.brand}>
        Ryuzaki
      </Link>
      <nav aria-label="Site" className={n.links}>
        {LINKS.map((l) => (
          <Link key={l.href} href={l.href} className={l.match(path) ? n.active : undefined} aria-current={l.match(path) ? "page" : undefined}>
            {l.label}
          </Link>
        ))}
      </nav>
      <span className={n.local}>Files stay on this computer</span>
    </header>
  );
}
