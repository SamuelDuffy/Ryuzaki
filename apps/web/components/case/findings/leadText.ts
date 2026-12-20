// v2 lead drafts (#88): the typed claim and each citation's observed detail as plain words.
// Ids, field names, offsets and hashes only, never text (a text observation is a hash and a span).
import type { CitationObservation, TypedClaim } from "@/lib/api/leadReviews";

const CLAIM: Record<TypedClaim["kind"], string> = {
  term_match: "Term match",
  same_account_activity: "Same account activity",
  copied_exhibit: "Copied exhibit",
  timing: "Timing",
  contact_between: "Contact between",
  handle_role: "Handle role",
  same_person: "Same person",
};
const FIELD: Record<CitationObservation["field"], string> = {
  account: "Account",
  native_id: "Native id",
  time_utc: "Time (UTC)",
  text: "Text",
  handle_listed: "Listed handle",
};

function subject(x: TypedClaim["subjects"][number]): string {
  if (x.type === "exhibit") return x.file_id;
  if (x.type === "account") return x.label;
  if (x.type === "query") return `query ${x.index}`;
  if (x.type === "value") return `value ${x.sha256.slice(0, 8)}`;
  return "any";
}

/** v2 drafts: the observed detail, never text (a text observation is a hash and a span). */
export function observedText(o: CitationObservation): string {
  if (o.span)
    return `${FIELD[o.field]}: characters ${o.span.start}–${o.span.end} of text ${o.span.view_sha256.slice(0, 8)}`;
  return `${FIELD[o.field]}: ${o.value ?? ""}`;
}

export function claimText(c: TypedClaim): string {
  return `${CLAIM[c.kind]} (${c.subjects.map(subject).join(", ")})`;
}
