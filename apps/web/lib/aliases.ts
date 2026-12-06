// Alias links (F6) and name-based alias suggestions (A6). Deterministic, names only: no model,
// no message text. A suggestion is never applied by itself; the examiner presses Link.

export interface AccountRef {
  fileId: string;
  account: string;
}

/** What the examiner based a link on (the API's `LinkBasis` codes). */
export type LinkBasis = "account_names" | "case_documents" | "examiner_knowledge" | "other";

/** The choices, as offered when linking. */
export const BASIS_OPTIONS: { value: LinkBasis; label: string }[] = [
  { value: "account_names", label: "Similar account names" },
  { value: "case_documents", label: "Case documents (e.g. subscriber records)" },
  { value: "examiner_knowledge", label: "Examiner’s own knowledge" },
  { value: "other", label: "Other" },
];

/** How a basis reads after "Basis:" under a linked pair and in the case history. */
export const BASIS_TEXT: Record<LinkBasis, string> = {
  account_names: "similar account names",
  case_documents: "case documents",
  examiner_knowledge: "examiner’s own knowledge",
  other: "other",
};

export const BASIS_NOTE_MAX = 200;

/** Two accounts the examiner linked as one person. Only combined in a comparison when the examiner ticks "Include linked accounts" (F6b). */
export interface AliasLink {
  a: AccountRef;
  b: AccountRef;
  source: "examiner" | "suggestion";
  /** Null or missing: not recorded (a link saved before the basis was asked for). */
  basis?: LinkBasis | null;
  /** The examiner's short note on the basis (kept with the case; never in the audit trail). */
  note?: string | null;
}

export interface AliasSuggestion {
  a: AccountRef;
  b: AccountRef;
  /** Plain-language reason, shown to the examiner. */
  reason: string;
}

export const refKey = (r: AccountRef) => `${r.fileId}\u0000${r.account}`;
export const pairKey = (a: AccountRef, b: AccountRef) => [refKey(a), refKey(b)].sort().join("\u0001");
export const sameRef = (a: AccountRef | null | undefined, b: AccountRef | null | undefined) =>
  !!a && !!b && a.fileId === b.fileId && a.account === b.account;

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const fold = (x: string) => x.normalize("NFKC").toLowerCase().trim();
const isEmail = (x: string) => EMAIL.test(x.trim());
/** The part of the name a person picks: an email address's local part, else the whole name. */
const base = (x: string) => (isEmail(x) ? x.trim().slice(0, x.trim().indexOf("@")) : x);
const stripSuffix = (x: string) => fold(x).replace(/[\s_.\-\d]+$/u, "");
const tokens = (x: string) =>
  fold(x)
    .split(/[\s._\-+]+/u)
    .map((t) => t.replace(/\d+/gu, ""))
    .filter(Boolean);
const initialForm = (t: string[]) => (t.length >= 2 ? t[0][0] + t[t.length - 1] : null);

/** Why two account names look like the same person, or null. First matching rule wins. */
export function aliasReason(x: string, y: string): string | null {
  if (x === y) return "Same name";
  const email = isEmail(x) !== isEmail(y);
  const bx = base(x);
  const by = base(y);
  if (fold(bx) === fold(by) && fold(bx).length >= 3)
    return email ? "Email address matches the name" : "Same name apart from capital letters";
  const sx = stripSuffix(bx);
  const sy = stripSuffix(by);
  if (sx === sy && sx.length >= 3) return "Same name apart from a trailing _ or digits";
  const tx = tokens(bx);
  const ty = tokens(by);
  const cx = tx.join("");
  const cy = ty.join("");
  if (cx === cy && cx.length >= 3)
    return email ? "Email address matches the name" : "Same name written with different separators";
  const ix = initialForm(tx);
  const iy = initialForm(ty);
  const surname = (t: string[]) => (t.length >= 2 ? t[t.length - 1] : "");
  const longSurname = surname(tx).length >= 3 || surname(ty).length >= 3;
  // Only when one side is abbreviated: "k_osei" or "kosei" for "Kofi Osei", never two full first names.
  const abbreviated = (t: string[]) => t.length === 1 || t[0].length === 1;
  const sameInitial =
    (ix !== null && ix === cy) ||
    (iy !== null && iy === cx) ||
    (ix !== null && ix === iy && (abbreviated(tx) || abbreviated(ty)));
  if (longSurname && sameInitial)
    return email ? "Email address matches the initial and surname" : "Same initial and surname";
  return null;
}

/** Groups of accounts joined by links (each group is one person in the examiner's view). */
export function linkGroups(links: AliasLink[]): Map<string, string> {
  const parent = new Map<string, string>();
  const find = (k: string): string => {
    const p = parent.get(k) ?? k;
    if (p === k) return k;
    const root = find(p);
    parent.set(k, root);
    return root;
  };
  for (const l of links) {
    const ra = find(refKey(l.a));
    const rb = find(refKey(l.b));
    if (!parent.has(ra)) parent.set(ra, ra);
    if (ra !== rb) parent.set(rb, ra);
  }
  const out = new Map<string, string>();
  for (const k of parent.keys()) out.set(k, find(k));
  return out;
}

export function linked(links: AliasLink[], a: AccountRef, b: AccountRef): boolean {
  const g = linkGroups(links);
  const ga = g.get(refKey(a));
  return ga !== undefined && ga === g.get(refKey(b));
}

/** Name-based suggestions between accounts in DIFFERENT files, skipping pairs already linked
 *  (directly or through other links) and pairs the examiner dismissed. */
export function suggestAliases(
  files: { id: string; accounts: { name: string }[] }[],
  links: AliasLink[],
  dismissed: Set<string>,
): AliasSuggestion[] {
  const groups = linkGroups(links);
  const all = files.flatMap((f) => f.accounts.map((a) => ({ fileId: f.id, account: a.name })));
  const out: AliasSuggestion[] = [];
  for (let i = 0; i < all.length; i++) {
    for (let j = i + 1; j < all.length; j++) {
      const a = all[i];
      const b = all[j];
      if (a.fileId === b.fileId || dismissed.has(pairKey(a, b))) continue;
      const ga = groups.get(refKey(a));
      if (ga !== undefined && ga === groups.get(refKey(b))) continue;
      const reason = aliasReason(a.account, b.account);
      if (reason) out.push({ a, b, reason });
    }
  }
  return out;
}
