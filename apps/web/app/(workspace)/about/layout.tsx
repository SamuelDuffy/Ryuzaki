import type { ReactNode } from "react";
import { SettingsNav } from "@/components/shell/SettingsNav";

/** Settings > About. */
export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <SettingsNav />
      {children}
    </>
  );
}
