// The one app-wide time formatter. Every displayed instant goes through `formatInstant`, which
// always names its zone: "UTC" for UTC, otherwise the offset at that instant ("UTC+01:00"), with
// the IANA zone kept for the tooltip. Display only: a zone choice never changes an instant, an
// exhibit's timestamp or a saved filter. Use the <Timestamp> component in React.
import { offsetAt, offsetText, validZone } from "@/lib/caseScope";

export type TimeStyle = "datetime" | "seconds" | "date" | "time" | "short";

const OPTS: Record<TimeStyle, Intl.DateTimeFormatOptions> = {
  datetime: { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" },
  seconds: { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" },
  date: { day: "2-digit", month: "short", year: "numeric" },
  time: { hour: "2-digit", minute: "2-digit", hourCycle: "h23" },
  short: { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" },
};

const cache = new Map<string, Intl.DateTimeFormat>();
function fmt(style: TimeStyle, zone: string) {
  const k = `${style}|${zone}`;
  let f = cache.get(k);
  if (!f) {
    f = new Intl.DateTimeFormat("en-GB", { ...OPTS[style], timeZone: zone });
    cache.set(k, f);
  }
  return f;
}

export type FormattedInstant = {
  /** Date and/or time in the zone, without the zone. */
  text: string;
  /** The zone as shown: "UTC" or "UTC+01:00". */
  zoneLabel: string;
  /** IANA zone the text is in. */
  zone: string;
  /** The instant in ISO 8601 UTC, for <time dateTime> and copying. */
  iso: string;
};

/** Format an instant in `zone` (IANA; invalid falls back to UTC). Returns null for an
 *  unparseable value: show it as undated, never as a guessed time. */
export function formatInstant(value: string | number | Date, zone = "UTC", style: TimeStyle = "datetime"): FormattedInstant | null {
  const d = value instanceof Date ? value : new Date(value);
  const t = d.getTime();
  if (Number.isNaN(t)) return null;
  const z = zone === "UTC" || validZone(zone) ? zone : "UTC";
  const off = z === "UTC" ? 0 : offsetAt(z, t);
  const zoneLabel = z === "UTC" ? "UTC" : `UTC${offsetText(off)}`;
  return { text: fmt(style, z).format(d).replace(",", ""), zoneLabel, zone: z, iso: d.toISOString() };
}

/** Plain text with the zone, for titles, exports and aria labels: "14 Mar 2026 09:04 UTC". */
export function instantText(value: string | number | Date, zone = "UTC", style: TimeStyle = "datetime"): string {
  const f = formatInstant(value, zone, style);
  return f ? `${f.text} ${f.zoneLabel}` : "Undated";
}

/** A relative age for "last activity" columns, always paired with the absolute time. */
export function ageText(value: string | number | Date, now = Date.now()): string {
  const t = new Date(value).getTime();
  if (Number.isNaN(t)) return "";
  const days = Math.floor((now - t) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30);
  return months === 1 ? "a month ago" : `${months} months ago`;
}
