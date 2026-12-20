import type { ReactNode } from "react";
import "@fontsource-variable/schibsted-grotesk";
import { AppShell } from "@/components/shell/AppShell";

/** Every product route: the global bar (Cases, Processing, Settings) above the page. */
export default function WorkspaceLayout({ children }: { children: ReactNode }) {
  return <AppShell>{children}</AppShell>;
}
