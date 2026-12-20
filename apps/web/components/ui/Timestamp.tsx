"use client";

// One instant, always with its zone (lib/format/time.ts). `assumed`: the source gave no zone and
// the time was read as UTC; shown, never hidden. A missing or unparseable value reads "Undated".
import { formatInstant, type TimeStyle } from "@/lib/format/time";
import u from "./ui.module.css";

export function Timestamp({
  value,
  zone = "UTC",
  style = "datetime",
  assumed = false,
  className,
}: {
  value: string | number | Date | null | undefined;
  zone?: string;
  style?: TimeStyle;
  assumed?: boolean;
  className?: string;
}) {
  const f = value == null ? null : formatInstant(value, zone, style);
  if (!f) return <span className={`${u.ts} ${u.muted}${className ? ` ${className}` : ""}`}>Undated</span>;
  const title = `${f.iso}${f.zone !== "UTC" ? ` (displayed in ${f.zone})` : ""}${assumed ? "; zone not stated by the source, read as UTC" : ""}`;
  return (
    <time dateTime={f.iso} title={title} className={`${u.ts}${className ? ` ${className}` : ""}`}>
      {f.text}
      <span className={u.tsZone}>{f.zoneLabel}</span>
      {assumed && <span className={u.tsNote}>assumed</span>}
    </time>
  );
}
