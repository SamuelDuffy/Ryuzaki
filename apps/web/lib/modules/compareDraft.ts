// The Compare draft contract: how another module opens Analysis > Authorship > Compare with two
// prefilled slots for the examiner to confirm. Evidence > "Compare selected" (registry action
// `compare-selected`) builds its link with `compareDraftHref`; the Compare route parses it with
// `parseCompareDraft`. Only ids travel in the URL: message refs (`E1.<parse_revision>.<row>`, as
// the Evidence `m` key) and opaque account refs (32 hex, as the scope `a` key), never a label or
// message text. The draft proposes; the examiner confirms the roles before anything runs.
//
//   /case/<id>/compare?src=evidence&qm=<message ref>&qa=<account ref>&km=<message ref>&ka=<account ref>
//
// Cross-compare hands a screened pair over as `?pair=<run>.<i>.<j>` instead (T02): the service pins
// a specification from what it screened, with the screening provenance, and the examiner confirms
// that specification.

export type DraftSlot = { message: string; account: string };
export type CompareDraft = { source: "evidence"; questioned: DraftSlot; known: DraftSlot };

export const MESSAGE_REF = /^E[1-9][0-9]{0,3}\.[0-9a-f]{32}\.\d{1,7}$/;
export const ACCOUNT_REF = /^[0-9a-f]{32}$/;
const SOURCES = ["evidence"] as const;

/** The exhibit id of a message ref ("E2" of "E2.<rev>.7"). */
export const exhibitOf = (messageRef: string) => messageRef.split(".")[0] ?? "";

/** The Compare route with a draft for the examiner to confirm. */
export function compareDraftHref(caseId: string, d: CompareDraft): string {
  const q = new URLSearchParams({ src: d.source, qm: d.questioned.message, qa: d.questioned.account, km: d.known.message, ka: d.known.account });
  return `/case/${caseId}/compare?${q.toString()}`;
}

type Query = Record<string, string | string[] | undefined>;
const one = (q: Query, k: string, re: RegExp) => {
  const v = q[k];
  return typeof v === "string" && re.test(v) ? v : null;
};

/** The draft a Compare URL carries, or null when it carries none or any part is malformed. */
export function parseCompareDraft(q: Query): CompareDraft | null {
  const source = SOURCES.find((s) => s === q.src);
  const qm = one(q, "qm", MESSAGE_REF);
  const qa = one(q, "qa", ACCOUNT_REF);
  const km = one(q, "km", MESSAGE_REF);
  const ka = one(q, "ka", ACCOUNT_REF);
  if (!source || !qm || !qa || !km || !ka) return null;
  return { source, questioned: { message: qm, account: qa }, known: { message: km, account: ka } };
}

/** Why two selected messages cannot form a Compare draft, or null when they can. A sender may
 *  use it to disable "Compare selected" with the reason; Compare shows it again on arrival. */
export function draftProblem(a: DraftSlot, b: DraftSlot): string | null {
  if (a.account === b.account) return "Both messages are from the same account: Compare needs a questioned and a known writer.";
  return null;
}
