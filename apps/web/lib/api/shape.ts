// A response must carry the fields a panel reads before the panel renders it. A body without
// them (an older or failing API, a stub) becomes an ordinary error, never a page crash.
export function expectKeys<T>(x: T, ...keys: string[]): T {
  const ok = typeof x === "object" && x !== null && keys.every((k) => k in x);
  if (!ok) throw new Error("The service returned an unexpected response.");
  return x;
}
