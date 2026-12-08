// F6b: pooling the accounts the examiner linked as one person into one side of a comparison.
// Opt-in per comparison. The link is the examiner's assumption; Ryuzaki never establishes it.
import { linkGroups, refKey, type AccountRef, type AliasLink, type LinkBasis } from "./aliases";

export interface PooledRef {
  ref: AccountRef;
  /** The basis of the link that joins this account (null = not recorded). */
  basis: LinkBasis | null;
}

/** The accounts linked to `side` (directly or through other links), without `side` itself. */
export function linkedAccounts(links: AliasLink[], side: AccountRef | null): PooledRef[] {
  if (!side) return [];
  const groups = linkGroups(links);
  const root = groups.get(refKey(side));
  if (root === undefined) return [];
  const seen = new Set([refKey(side)]);
  const out: PooledRef[] = [];
  const sideKey = refKey(side);
  for (const l of links) {
    for (const ref of [l.a, l.b]) {
      const k = refKey(ref);
      if (seen.has(k) || groups.get(k) !== root) continue;
      seen.add(k);
      // Prefer the direct link to the side's account; else the first link that touches it.
      const touching = links.filter((x) => refKey(x.a) === k || refKey(x.b) === k);
      const direct = touching.find((x) => refKey(x.a) === sideKey || refKey(x.b) === sideKey);
      out.push({ ref, basis: (direct ?? touching[0])?.basis ?? null });
    }
  }
  return out;
}

/**
 * Why `pooled` can't go into a side, or null when it can. An account is on one side only: a
 * linked account that is the other side's account, or is pooled into the other side, refuses
 * pooling. `unsendable` says why an account's file can't be sent (demo file, records file).
 */
export function poolProblem(
  sideName: "known" | "questioned",
  pooled: PooledRef[],
  other: { account: AccountRef | null; pooled: PooledRef[] },
  unsendable: (ref: AccountRef) => string | null,
): string | null {
  const otherName = sideName === "known" ? "questioned" : "known";
  const otherKeys = new Set(other.pooled.map((p) => refKey(p.ref)));
  for (const { ref } of pooled) {
    const where = `${ref.account} (${ref.fileId})`;
    if (other.account && refKey(other.account) === refKey(ref))
      return `Can’t include linked accounts: ${where} is linked to the ${sideName} account but is the ${otherName} account. An account can be on one side only. Unlink it or compare without linked accounts.`;
    if (otherKeys.has(refKey(ref)))
      return `Can’t include linked accounts: ${where} is also being included in the ${otherName} writing. An account can be on one side only.`;
    const why = unsendable(ref);
    if (why) return `Can’t include linked accounts: ${where} ${why}`;
  }
  return null;
}
