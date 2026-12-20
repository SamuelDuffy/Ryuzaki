"use client";

// The breadcrumb of a Methods and validation page (Settings > Methods and validation > page).
import { usePathname } from "next/navigation";
import { Crumbs, SETTINGS_NAV } from "./frames";

export function MethodsCrumbs() {
  const path = usePathname() ?? "";
  const methods = SETTINGS_NAV.find((i) => i.href === "/research");
  const page = methods?.children?.find((c) => c.match(path));
  const trail = [
    { label: "Settings", href: "/settings" },
    page ? { label: "Methods and validation", href: "/research" } : { label: "Methods and validation" },
    ...(page ? [{ label: page.label }] : []),
  ];
  return <Crumbs trail={trail} note="Read-only. Every figure names the file under artifacts/ it came from." />;
}
