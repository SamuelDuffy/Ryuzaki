import type { ReactNode } from "react";
import { SettingsNav } from "@/components/shell/SettingsNav";

/** Settings: sub-navigation above each settings page. */
export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <SettingsNav />
      {children}
    </>
  );
}
