"use client";

// The application frame: the global bar (Cases, Processing, Settings) above whatever the route
// renders. Routes render their own <main id="main">. Compare and Cross-compare are not global
// destinations: they live in a case's Analysis section.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useMemo, type ReactNode } from "react";
import { Icon, type IconName } from "@/components/ui/Icon";
import { useShortcutHelp, useShortcuts } from "@/components/ui/Shortcuts";
import { useRouter } from "next/navigation";
import a from "./shell.module.css";

const GLOBAL: { href: string; label: string; icon: IconName; keys: string; match: (p: string) => boolean }[] = [
  {
    href: "/",
    label: "Cases",
    icon: "cases",
    keys: "g h",
    match: (p) => p === "/" || p.startsWith("/case") || p.startsWith("/workspace") || p.startsWith("/report") || p.startsWith("/compare"),
  },
  { href: "/lab", label: "Processing", icon: "processing", keys: "g p", match: (p) => p.startsWith("/lab") },
  {
    href: "/settings",
    label: "Settings",
    icon: "settings",
    keys: "g s",
    match: (p) => p.startsWith("/settings") || p.startsWith("/research") || p.startsWith("/about"),
  },
];

export function GlobalNav() {
  const path = usePathname();
  const router = useRouter();
  const help = useShortcutHelp();
  const shortcuts = useMemo(
    () => GLOBAL.map((g) => ({ keys: g.keys, label: `Go to ${g.label}`, group: "Go to", run: () => router.push(g.href) })),
    [router],
  );
  useShortcuts(shortcuts);
  return (
    <header className={a.globalBar}>
      <Link href="/" className={a.brand} aria-label="Ryuzaki, cases">
        Ryuzaki
      </Link>
      <nav aria-label="Global" className={a.globalNav}>
        {GLOBAL.map((g) => {
          const on = g.match(path);
          return (
            <Link key={g.href} href={g.href} className={a.globalLink} aria-current={on ? "page" : undefined}>
              <Icon name={g.icon} size={15} />
              {g.label}
            </Link>
          );
        })}
      </nav>
      <span className={a.globalNote}>
        <Icon name="lock" size={13} />
        Files stay on this computer
      </span>
      <button type="button" className={a.globalIconBtn} onClick={help} aria-label="Keyboard shortcuts" title="Keyboard shortcuts (?)">
        <Icon name="keyboard" size={16} />
      </button>
    </header>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  return (
    <div className={a.app}>
      <GlobalNav />
      <div className={a.appBody}>{children}</div>
    </div>
  );
}
