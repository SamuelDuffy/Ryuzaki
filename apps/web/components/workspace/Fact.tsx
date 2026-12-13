// One piece of a report's material information (lib/reportFormat.ts), in an element marked
// data-fact so the parity tests can compare the web views with the printable report.
import type { ElementType } from "react";
import type { Fact } from "@/lib/reportFormat";

export type FactMap = ReadonlyMap<string, string>;

export const factMap = (facts: Fact[]): FactMap => new Map(facts);

/** Keys with this prefix, in the report's order. */
export const factKeys = (fx: FactMap, prefix: string) => [...fx.keys()].filter((k) => k.startsWith(prefix));

export function F({
  fx,
  k,
  as: Tag = "span",
  className,
  testId,
}: {
  fx: FactMap;
  k: string;
  as?: ElementType;
  className?: string;
  testId?: string;
}) {
  const text = fx.get(k);
  if (text === undefined) return null;
  return (
    <Tag data-fact={k} className={className} data-testid={testId}>
      {text}
    </Tag>
  );
}
