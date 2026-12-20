// The last case location (hash) visited per case, in this browser, for Overview's "Resume".
// A convenience only (local storage; may be empty).
const key = (id: string) => `ryuzaki.last.${id}`;

export function lastLocation(caseId: string): string | null {
  try {
    const v = window.localStorage.getItem(key(caseId));
    return v && v.startsWith("#") ? v : null;
  } catch {
    return null;
  }
}

export function rememberLocation(caseId: string, hash: string) {
  if (!hash || hash.startsWith("#overview") || hash === "#") return;
  try {
    window.localStorage.setItem(key(caseId), hash);
  } catch {
    /* not kept */
  }
}
