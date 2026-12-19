// Plain words and UTC formats for evidence event metadata (no message text).
import type { EvidenceEvent } from "@/lib/api/types";
import { fmtDay, fmtTime, zoneName } from "@/lib/caseScope";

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

/** The time in the display zone, with UTC alongside when the zone isn't UTC. */
export function timeText(ev: EvidenceEvent, tz = "UTC"): string {
  const t = ev.timestamp;
  if (!t.utc) return t.reason === "unreadable" ? "Time unreadable" : "No time";
  const utc = `${fmtDay(t.utc, "UTC")}, ${fmtTime(t.utc, "UTC")} UTC`;
  if (tz === "UTC") return utc;
  return `${fmtDay(t.utc, tz)}, ${fmtTime(t.utc, tz)} ${zoneName(tz)} (${utc})`;
}

/** How the time was read: explicit, assumed (zoneless read as UTC) or unknown. */
export function timeBasis(ev: EvidenceEvent): string {
  const t = ev.timestamp;
  if (t.status === "explicit") return "explicit in the source";
  if (t.status === "assumed")
    return t.reason === "zoneless_read_as_utc" ? "no zone in the source, read as UTC" : "basis not recorded";
  return t.reason === "unreadable" ? "the source time can’t be read" : "the source has no time";
}
