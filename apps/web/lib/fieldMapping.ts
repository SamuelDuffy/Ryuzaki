// F7b field mappings for CSV / JSON records files whose format isn't recognised.
//
// An approved mapping belongs to the uploaded File itself: the API client sends it with every
// request that reads that file (preview, compare, account preview, saving to a case), so the
// workspace's existing upload paths keep working unchanged. Kept in memory for this tab only;
// a saved case stores it on the API and re-registers it when the case is opened.
import type { FieldInfo, FieldMapping, MappingProposalShown, MappingSource, ValueShape } from "./api/types";

/** An approved mapping, where it came from, and the suggestion shown before it (if any). */
export interface MappingEntry {
  mapping: FieldMapping;
  source: MappingSource;
  proposal?: MappingProposalShown;
}

const registry = new WeakMap<File, MappingEntry>();

/** Record the approved mapping for this file (after the examiner pressed "Use this mapping"). */
export function setMapping(
  file: File,
  mapping: FieldMapping,
  source: MappingSource,
  proposal?: MappingProposalShown,
): void {
  registry.set(file, { mapping, source, ...(proposal ? { proposal } : {}) });
}

export function mappingOf(file: File): MappingEntry | undefined {
  return registry.get(file);
}

/** `short` names the role in sentences ("Author and Message text both use the same field"). */
export const ROLES = [
  { key: "speaker", label: "Author (who wrote each message)", short: "Author", required: true },
  { key: "text", label: "Message text", short: "Message text", required: true },
  { key: "timestamp", label: "Time", short: "Time", required: false },
  { key: "conversation_id", label: "Conversation", short: "Conversation", required: false },
] as const;
export type Role = (typeof ROLES)[number]["key"];

const KIND_LABEL: Record<string, string> = {
  text: "text",
  timestamp: "ISO times",
  other_date: "dates (not ISO, can’t be read as times)",
  number: "numbers",
  email: "e-mail addresses",
  url: "links",
  boolean: "true/false",
  list: "lists",
  object: "nested records",
  mixed: "mixed values",
  empty: "empty",
};

const pct = (x: number) => `${Math.round(x * 100)}%`;
const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;

/** "text, filled in 100%, median 12 words" — the field's statistics, never a value. */
export function fieldSummary(f: FieldInfo): string {
  const parts = [KIND_LABEL[f.kind] ?? f.kind, `filled in ${pct(f.fill_rate)}`];
  if (f.median_words != null) parts.push(`median ${plural(f.median_words, "word")}`);
  if (f.distinct_rate != null && f.distinct_rate <= 0.5) parts.push(`${pct(f.distinct_rate)} distinct`);
  return parts.join(", ");
}

/** A redacted value: "text, 42 characters, 8 words". */
export function shapeText(v: ValueShape | undefined): string {
  if (!v || v.kind === "empty") return "empty";
  if (v.kind === "text") return `text, ${plural(v.chars ?? 0, "character")}, ${plural(v.words ?? 0, "word")}`;
  if (v.kind === "list") return `list of ${plural(v.items ?? 0, "item")}`;
  return SHAPE_LABEL[v.kind] ?? v.kind;
}

const SHAPE_LABEL: Record<string, string> = {
  timestamp: "ISO time",
  other_date: "date (not ISO)",
  number: "number",
  email: "e-mail address",
  url: "link",
  boolean: "true/false",
  object: "nested record",
};

/** Only the roles the examiner chose, as the API expects them. */
export function toMapping(draft: Partial<Record<Role, string>>): FieldMapping | null {
  if (!draft.speaker || !draft.text) return null;
  return {
    speaker: draft.speaker,
    text: draft.text,
    timestamp: draft.timestamp || null,
    conversation_id: draft.conversation_id || null,
  };
}
