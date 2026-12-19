// Small formatting helpers shared by the lab request panels.
import type { LabRequestOut } from "@/lib/api/lab";

export type Act = (p: Promise<LabRequestOut>, done: string) => Promise<void>;

export const time = (iso: string) =>
  `${iso.replace("T", " ").slice(0, 16)} UTC`;

export function bytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

/** The exhibit in the case workspace's Evidence tab. */
export const exhibitHref = (caseId: string, f: string) =>
  `/case/${caseId}#evidence?f=${f}`;

/** "snake_case" as words. */
export const words = (s: string) => s.replaceAll("_", " ");
