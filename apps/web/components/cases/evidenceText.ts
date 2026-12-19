// Plain words and UTC formats for evidence event metadata (no message text).
import type { EvidenceEvent } from "@/lib/api/types";

export const EXCLUDED: Record<string, string> = {
  media: "media placeholder",
  empty: "empty",
  system: "system notice",
  bot: "bot",
  quote: "quote only",
  forward: "forwarded",
};

export const REPLY: Record<string, string> = {
  resolved: "reply",
  target_missing: "reply, target not in export",
  ambiguous: "reply, target ambiguous",
};

export const dayFmt = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});
export const timeFmt = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });

export function timeText(ev: EvidenceEvent): string {
  const t = ev.timestamp;
  if (!t.utc) return t.reason === "unreadable" ? "Time unreadable" : "No time";
  const d = new Date(t.utc);
  return `${dayFmt.format(d)}, ${timeFmt.format(d)} UTC`;
}

/** How the time was read: explicit, assumed (zoneless read as UTC) or unknown. */
export function timeBasis(ev: EvidenceEvent): string {
  const t = ev.timestamp;
  if (t.status === "explicit") return "explicit in the source";
  if (t.status === "assumed")
    return t.reason === "zoneless_read_as_utc" ? "no zone in the source, read as UTC" : "basis not recorded";
  return t.reason === "unreadable" ? "the source time can’t be read" : "the source has no time";
}
