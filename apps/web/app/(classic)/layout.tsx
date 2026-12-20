import type { ReactNode } from "react";
import "@fontsource-variable/schibsted-grotesk";
import { AppShell } from "@/components/shell/AppShell";
import { SettingsNav } from "@/components/shell/SettingsNav";

/** The research pages: Settings > Methods and validation, under the global bar. */
export default function ClassicLayout({ children }: { children: ReactNode }) {
  return (
    <AppShell>
      <SettingsNav />
      <main id="main" className="classic-main">
        {children}
      </main>
    </AppShell>
  );
}
