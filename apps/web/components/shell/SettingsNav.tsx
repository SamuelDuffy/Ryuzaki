"use client";

// Settings sub-navigation: Preferences, Models, Methods and validation (the research pages: how
// the installed method was validated), About.
import Link from "next/link";
import { usePathname } from "next/navigation";
import s from "./settings.module.css";

const ITEMS = [
  { href: "/settings", label: "Preferences", match: (p: string) => p === "/settings" },
  { href: "/settings/models", label: "Models", match: (p: string) => p.startsWith("/settings/models") },
  { href: "/research", label: "Methods and validation", match: (p: string) => p.startsWith("/research") },
  { href: "/about", label: "About", match: (p: string) => p.startsWith("/about") },
];

export function SettingsNav() {
  const p = usePathname();
  return (
    <div className={s.bar}>
      <span className={s.title}>Settings</span>
      <nav aria-label="Settings" className={s.nav}>
        {ITEMS.map((i) => (
          <Link key={i.href} href={i.href} className={s.link} aria-current={i.match(p) ? "page" : undefined}>
            {i.label}
          </Link>
        ))}
      </nav>
    </div>
  );
}
