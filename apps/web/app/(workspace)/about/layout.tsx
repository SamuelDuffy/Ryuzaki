import type { ReactNode } from "react";
import { SettingsFrame } from "@/components/global/frames";

/** Settings > About. */
export default function AboutLayout({ children }: { children: ReactNode }) {
  return <SettingsFrame>{children}</SettingsFrame>;
}
