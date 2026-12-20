// Per-viewer conveniences kept in this browser only (local storage): recent cases, theme,
// density, the display zone for global lists. Never evidence, scope or anything that must
// persist: reading or writing may fail (private window), and the app works without it.
// Browser-only functions; PREFS_SCRIPT is a plain string for the root layout.

const get = (k: string) => {
  try {
    return window.localStorage.getItem(k);
  } catch {
    return null;
  }
};
const set = (k: string, v: string) => {
  try {
    window.localStorage.setItem(k, v);
  } catch {
    /* not remembered */
  }
};

export type RecentCase = { id: string; name: string; at: number };
const RECENT = "ryuzaki.recentCases";

export function recentCases(): RecentCase[] {
  try {
    const x = JSON.parse(get(RECENT) ?? "[]") as RecentCase[];
    return Array.isArray(x) ? x.filter((c) => /^[0-9a-f]{32}$/.test(c.id) && typeof c.name === "string").slice(0, 8) : [];
  } catch {
    return [];
  }
}

export function rememberCase(id: string, name: string) {
  const rest = recentCases().filter((c) => c.id !== id);
  set(RECENT, JSON.stringify([{ id, name: name.slice(0, 200), at: Date.now() }, ...rest].slice(0, 8)));
}

export function forgetCase(id: string) {
  set(RECENT, JSON.stringify(recentCases().filter((c) => c.id !== id)));
}

export type Theme = "light" | "dark";
export type Density = "compact" | "comfortable";
export type Prefs = { theme: Theme; density: Density; zone: string };
const PREFS = "ryuzaki.prefs";
export const DEFAULT_PREFS: Prefs = { theme: "light", density: "compact", zone: "UTC" };

export function readPrefs(): Prefs {
  try {
    const p = JSON.parse(get(PREFS) ?? "{}") as Partial<Prefs>;
    return {
      theme: p.theme === "dark" ? "dark" : "light",
      density: p.density === "comfortable" ? "comfortable" : "compact",
      zone: typeof p.zone === "string" && p.zone ? p.zone : "UTC",
    };
  } catch {
    return DEFAULT_PREFS;
  }
}

export function writePrefs(p: Prefs) {
  set(PREFS, JSON.stringify(p));
  applyPrefs(p);
}

export function applyPrefs(p: Prefs) {
  const el = document.documentElement;
  el.dataset.theme = p.theme;
  el.dataset.density = p.density;
}

/** Inline script for <head>: applies theme and density before first paint. */
export const PREFS_SCRIPT = `try{var p=JSON.parse(localStorage.getItem("${PREFS}")||"{}");var d=document.documentElement;d.dataset.theme=p.theme==="dark"?"dark":"light";d.dataset.density=p.density==="comfortable"?"comfortable":"compact";}catch(e){}`;
