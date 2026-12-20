// Legacy entry links (before the case-first redesign) and where they go now. Pure functions so
// the redirects are testable; the pages call them server-side.
//   /?case=<id>[&spec|pair|q|k]  -> /case/<id>/compare?...   (Analysis > Authorship > Compare)
//   /search?case=<id>            -> /case/<id>/cross-compare (Analysis > Authorship > Cross-compare)
//   either without a valid case  -> Cases, with a prompt to choose one
export type Query = Record<string, string | string[] | undefined>;

export const CASE_ID = /^[0-9a-f]{32}$/;
const EXHIBIT_ACCOUNT = /^(E[1-9][0-9]{0,3}):(.{1,200})$/;
const SPEC = /^[0-9a-f]{32}$/;
const PAIR = /^[0-9a-f]{32}\.[0-9]{1,5}\.[0-9]{1,5}$/;

function one(v: string | string[] | undefined): string | undefined {
  if (typeof v === "string") return v;
  return Array.isArray(v) ? v[0] : undefined;
}

/** A case id from a legacy link: decoded once (a copied link may carry it encoded), trimmed. */
export function legacyCaseId(v: string | string[] | undefined): string | null {
  const raw = one(v);
  if (!raw) return null;
  let x = raw.trim();
  try {
    x = decodeURIComponent(x);
  } catch {
    return null;
  }
  return CASE_ID.test(x) ? x : null;
}

/** Bench inputs a legacy link may carry, kept only when valid (as the bench page checks them). */
export function compareQuery(q: Query): URLSearchParams {
  const out = new URLSearchParams();
  const spec = one(q.spec);
  const pair = one(q.pair);
  if (spec && SPEC.test(spec)) out.set("spec", spec);
  else if (pair && PAIR.test(pair)) out.set("pair", pair);
  else {
    for (const k of ["q", "k"] as const) {
      const v = one(q[k]);
      if (v && EXHIBIT_ACCOUNT.test(v)) out.set(k, v);
    }
  }
  return out;
}

/** Where a request to `/` goes: null = render Cases. */
export function rootRedirect(q: Query): string | null {
  if (q.case === undefined) return null;
  const id = legacyCaseId(q.case);
  if (!id) return "/?notice=invalid-case";
  const qs = compareQuery(q).toString();
  return `/case/${id}/compare${qs ? `?${qs}` : ""}`;
}

export function searchRedirect(q: Query): string {
  const id = legacyCaseId(q.case);
  return id ? `/case/${id}/cross-compare` : "/?intent=cross-compare";
}
