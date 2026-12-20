import type { ReactNode } from "react";
import { SettingsFrame } from "@/components/global/frames";

/** Settings: one navigation beside every settings page. */
export default function SettingsLayout({ children }: { children: ReactNode }) {
  return <SettingsFrame>{children}</SettingsFrame>;
}
