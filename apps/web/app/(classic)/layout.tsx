import type { ReactNode } from "react";
import "@fontsource-variable/schibsted-grotesk";
import "./research.css";
import { AppShell } from "@/components/shell/AppShell";
import { SettingsFrame } from "@/components/global/frames";
import { MethodsCrumbs } from "@/components/global/MethodsCrumbs";

/** The research pages: Settings > Methods and validation, under the global bar. Read-only; every
 *  number on them names the file under artifacts/ it came from. */
export default function ClassicLayout({ children }: { children: ReactNode }) {
  return (
    <AppShell>
      <SettingsFrame>
        <main id="main" className="classic-main research-main">
          <MethodsCrumbs />
          {children}
        </main>
      </SettingsFrame>
    </AppShell>
  );
}
