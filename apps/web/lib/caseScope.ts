// The case workspace's one shared scope, kept in the URL hash so every module (Evidence,
// Timeline, Communications, Style change) reads the same selection and a reload or Back keeps it:
//   #timeline?f=E1,E2&a=<account_ref>&from=2026-03-01&to=2026-03-02&tz=Europe/London&tp=all&g=hour
// Shared keys: exhibits (f), accounts (a), calendar days in the display zone (from/to), the
// display zone (tz), the time policy (tp=all: assumed times included), the evidence types
// (k=record,image: artifact kinds; RP03) and the examiner's declared export coverage
// (cov=E1/<start>/<end>,...: half-open UTC intervals). Module keys follow,
// each with its own pattern; anything that doesn't match is dropped. Only exhibit ids, opaque
// refs, digests, dates and numbers go here: never a label or any message text.

// The hash tab is a module id of the case shell's registry (lib/modules/registry.ts). The first
// seven are the pre-redesign tabs; their bookmarks keep working unchanged.
export const CASE_TABS = [
  "overview",
  "evidence",
  "timeline",
  "communications",
  "reuse",
  "writing",
  "style",
  "boundaries",
  "accommodation",
  "analysis",
  "authorship",
  "cross-platform",
  "fragility",
  "reconstruction",
  "clocks",
  "media",
  "hypotheses",
  "leads",
  "objections",
  "acquisitions",
  "dependencies",
  "pool",
  "reports",
  "findings",
  "channels",
] as const;
export type CaseTab = (typeof CASE_TABS)[number];

export type CaseScope = {
  fileIds: string[];
  accountRefs: string[];
  /** Calendar days in the display zone, inclusive: "YYYY-MM-DD". */
  from: string;
  to: string;
  /** IANA display zone (default UTC). Bucketing and day bounds use it. */
  tz: string;
  /** Time policy: assumed (zoneless, read as UTC) times included where a module counts. */
  assumed: boolean;
  /** Evidence types (artifact kinds); empty = every type. Message-only modules read messages
   *  only, so a list without "message" leaves them nothing to show. */
  kinds: ArtifactKindParam[];
  /** Declared export coverage, the examiner's statement (never inferred): "E1/<start>/<end>",
   *  half-open, both bounds UTC instants; sorted, no repeats. The activity routes take it. */
  coverage: string[];
};

export const ARTIFACT_KIND_PARAMS = ["message", "record", "image", "document", "video", "audio", "unsupported"] as const;
export type ArtifactKindParam = (typeof ARTIFACT_KIND_PARAMS)[number];

export const EMPTY_SCOPE: CaseScope = { fileIds: [], accountRefs: [], from: "", to: "", tz: "UTC", assumed: false, kinds: [], coverage: [] };

/** True when the scope's evidence types leave out messages (message-only modules then show a
 *  note instead of counts). */
export const excludesMessages = (s: Pick<CaseScope, "kinds">) => s.kinds.length > 0 && !s.kinds.includes("message");

const FILE_ID = /^E[1-9][0-9]{0,3}$/;
export const DIGEST = /^[0-9a-f]{32}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const ZONE = /^(UTC|[A-Za-z]+(?:\/[A-Za-z0-9_+-]+){1,2})$/;
const UTC_INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?Z$/;
const KIND = new RegExp(`^(${ARTIFACT_KIND_PARAMS.join("|")})$`);
/** One coverage declaration in the URL. Only its shape is checked here: an impossible date or a
 *  start after the end reaches the API, which answers 400 `invalid_coverage` (shown inline). */
export const COVERAGE_ITEM = new RegExp(`^E[1-9][0-9]{0,3}/${UTC_INSTANT.source.slice(1, -1)}/${UTC_INSTANT.source.slice(1, -1)}$`);
/** Declarations the URL keeps (the API takes up to 200 per request). */
export const COVERAGE_MAX = 50;
const OFFSET_INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})$/;

/** Module keys and their patterns, in the order they are written (m last). */
const PARAMS: [string, RegExp][] = [
  // Timeline: granularity, selected bucket range, heatmap cell, undated list.
  ["g", /^(hour|day|week|month)$/],
  ["b", new RegExp(`^${UTC_INSTANT.source.slice(1, -1)}~${UTC_INSTANT.source.slice(1, -1)}$`)],
  ["cell", /^[0-6]\.(?:[0-9]|1[0-9]|2[0-3])$/],
  ["ud", /^1$/],
  // Event comparison: the event with its explicit offset, the window in seconds.
  ["ev", OFFSET_INSTANT],
  ["dur", /^[1-9][0-9]{0,8}$/],
  // Communications: focus account, edge types, sort, selected edge.
  ["focus", DIGEST],
  ["et", /^(direct|recipient|reply|co_post)(,(direct|recipient|reply|co_post)){0,3}$/],
  ["sort", /^(evidence|count|recent)$/],
  ["edge", DIGEST],
  // Reuse: search run, match classes, template filter, anchor message (exhibit.row), selected pair.
  ["rr", /^1$/],
  ["rc", /^(exact|normalized|near_copy)(,(exact|normalized|near_copy)){0,2}$/],
  ["rt", /^(exclude|only)$/],
  ["ra", /^E[1-9][0-9]{0,3}\.\d{1,7}$/],
  ["rp", DIGEST],
  // Writing features: eligibility (all messages), declared language, feature, applicability.
  ["we", /^all$/],
  ["wl", /^[a-z]{2,3}$/],
  ["wf", /^[a-z0-9_]{1,60}$/],
  ["wa", /^(not_applicable|all)$/],
  ["ws", /^1$/],
  // Style change: account, scan start, reference end, scan end (UTC), selected window.
  ["sa", DIGEST],
  ["ss", UTC_INSTANT],
  ["sr", UTC_INSTANT],
  ["se", UTC_INSTANT],
  ["sw", /^\d{1,3}$/],
  // Author boundaries (Phase 06): the account, the open segment (s<n>), mark (b<id>) or group (g<id>).
  ["ba", DIGEST],
  ["bi", /^(s\d{1,4}|b[0-9a-f]{32}|g[0-9a-f]{32})$/],
  // Accommodation (ER08): focal and partner accounts of the chosen dyad, declared language.
  ["af", DIGEST],
  ["ap", DIGEST],
  ["al", /^[a-z]{2,3}$/],
  // Search (RP04, reserved here): a run id and a saved query id (never the query text).
  ["s", DIGEST],
  ["sq", DIGEST],
  // Review (RP05, reserved here): review states, bookmarked only, a tag id (never its text), a
  // bulk operation to reopen.
  ["rv", /^(unreviewed|reviewed|needs_follow_up|not_relevant)(,(unreviewed|reviewed|needs_follow_up|not_relevant)){0,3}$/],
  ["bm", /^1$/],
  ["tg", DIGEST],
  ["op", DIGEST],
  // Mentions (optional 11): a mention type, an entity (e.<id>) or a string group (g.<id>).
  ["mn", /^(email|handle|name|other|e\.[0-9a-f]{32}|g\.[0-9a-f]{32})$/],
  // File checks (file-triage): type mismatches, flag-set matches, hide known-good files.
  ["fc", /^(hash_flagged|hide_known_good|type_mismatch)(,(hash_flagged|hide_known_good|type_mismatch)){0,2}$/],
  // Evidence views (absent = All artifacts): Conversations, Media, Files, Locations. A view never
  // changes the shared type scope (`k`); Files and Conversations narrow the kinds in their own query.
  ["vw", /^(map|gallery|conv|files)$/],
  // Evidence: a complete list's sort (column.dir) and the open conversation (its exhibit,
  // revision and lowest message row: refs only, never the conversation's native id).
  ["es", /^[a-z]{1,12}\.(asc|desc)$/],
  ["cv", /^E[1-9][0-9]{0,3}\.[0-9a-f]{32}\.\d{1,7}$/],
  // Analysis (analysis-media lane): Multimedia examination tool and record exhibit, the
  // reconstruction's record filter, a clock source row (exhibit:row), a fragility run.
  ["mt", /^(video|plane|sectors|metadata|audio)$/],
  ["mt", /^(video|plane|sectors|metadata|footwear)$/],
  // Footwear comparison (BT06): the reference the examiner chose for the selected questioned image.
  ["fwr", /^E[1-9][0-9]{0,3}$/],
  ["mx", /^E[1-9][0-9]{0,3}$/],
  // Video structure review (wave 7): the selected discontinuity (c<n>), and a video frame handed
  // to the Timeline (stream.pts.time-base denominator; the time base numerator is 1).
  ["vc", /^c[1-9][0-9]{0,3}$/],
  ["vf", /^\d{1,2}\.-?\d{1,15}\.[1-9]\d{0,9}$/],
  ["rf", /^(conflicts|missing|duplicates|undated|joined)$/],
  ["ck", /^E[1-9][0-9]{0,3}:\d{1,7}$/],
  ["fr", DIGEST],
  // Evidence channels (P07): list messages that have or lack one channel (channel.mode).
  ["chf", /^(lexical_text|timing|reply_structure|media_attachments)\.(available|missing)$/],
  // Overview: the drafted lead under review (AI-3; its review id, never its text).
  ["ld", DIGEST],
  // Authorship > Cross-platform eligibility: the selected ordered specification (its id).
  ["xs", DIGEST],
  // Findings: the open finding, and on Leads the selected investigation job (ids, never text).
  ["fd", DIGEST],
  ["lj", DIGEST],
  // Leads: the selected row of a job's reconciliation with notes (its row id, never text).
  ["nr", /^R[1-9][0-9]{0,3}$/],
  // Findings: the open hypothesis question (shared by Hypotheses and Acquisition planning), its
  // open entry (H1, O2, T1, U1), the open objection and the open acquisition candidate (ids only).
  ["hq", DIGEST],
  ["he", /^[HOTU][1-9][0-9]{0,2}$/],
  ["ob", DIGEST],
  ["ac", /^A[1-9][0-9]{0,2}$/],
  // Evidence: one non-message artifact (exhibit.parse_revision.locator key: r12 record, i image,
  // w whole file, p3 page, v0.9000 video frame, a0.0-48000 audio range; RP03), then one message
  // ref (exhibit.parse_revision.row), kept as before so older links still open.
  ["x", /^E[1-9][0-9]{0,3}\.[0-9a-f]{32}\.(m\d{1,7}|r\d{1,7}|p\d{1,5}|i|w|v\d{1,2}\.-?\d{1,15}|a\d{1,2}\.\d{1,12}-\d{1,12})$/],
  ["m", /^E[1-9][0-9]{0,3}\.[0-9a-f]{32}\.\d{1,7}$/],
];
export type ParamKey = (typeof PARAMS)[number][0];
export type CaseParams = Partial<Record<string, string>>;

export type CaseLocation = { tab: CaseTab; scope: CaseScope; params: CaseParams };

const list = (v: string | null, ok: RegExp) => [...new Set((v ?? "").split(",").filter((x) => ok.test(x)))].sort();

export function validZone(tz: string): boolean {
  if (!ZONE.test(tz)) return false;
  try {
    new Intl.DateTimeFormat("en-GB", { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

/** The tab, shared scope and module keys in a location hash; anything else is the overview. */
export function parseCaseHash(hash: string): CaseLocation {
  const h = hash.replace(/^#/, "");
  const [tabPart = "", query = ""] = h.split("?", 2);
  const tab = (CASE_TABS as readonly string[]).includes(tabPart) ? (tabPart as CaseTab) : "overview";
  // A "+" in the hash is literal (a UTC offset such as ev=...+01:00), not a space.
  const q = new URLSearchParams(query.replace(/\+/g, "%2B"));
  const day = (k: string) => (DAY.test(q.get(k) ?? "") ? (q.get(k) as string) : "");
  const tz = q.get("tz") ?? "UTC";
  const params: CaseParams = {};
  for (const [k, re] of PARAMS) {
    const x = q.get(k);
    if (x && re.test(x)) params[k] = x;
  }
  return {
    tab,
    scope: {
      fileIds: list(q.get("f"), FILE_ID),
      accountRefs: list(q.get("a"), DIGEST),
      from: day("from"),
      to: day("to"),
      tz: validZone(tz) ? tz : "UTC",
      assumed: q.get("tp") === "all",
      kinds: list(q.get("k"), KIND) as ArtifactKindParam[],
      coverage: list(q.get("cov"), COVERAGE_ITEM).slice(0, COVERAGE_MAX),
    },
    params,
  };
}

export function caseHash(loc: CaseLocation): string {
  const { scope: s, params } = loc;
  const parts: string[] = [];
  if (s.fileIds.length) parts.push(`f=${s.fileIds.join(",")}`);
  if (s.accountRefs.length) parts.push(`a=${s.accountRefs.join(",")}`);
  if (s.from) parts.push(`from=${s.from}`);
  if (s.to) parts.push(`to=${s.to}`);
  if (s.tz !== "UTC") parts.push(`tz=${s.tz}`);
  if (s.assumed) parts.push("tp=all");
  if (s.kinds.length) parts.push(`k=${[...s.kinds].sort().join(",")}`);
  if (s.coverage.length) parts.push(`cov=${s.coverage.join(",")}`);
  for (const [k, re] of PARAMS) {
    const x = params[k];
    if (x && re.test(x)) parts.push(`${k}=${x}`);
  }
  if (loc.tab === "overview" && !parts.length) return "";
  return `#${loc.tab}${parts.length ? `?${parts.join("&")}` : ""}`;
}

// ---- Time zones (display only; the API buckets in the same IANA zone) ----

const partsFmt = new Map<string, Intl.DateTimeFormat>();
/** The zone's UTC offset at instant `t`, in milliseconds. */
export function offsetAt(tz: string, t: number): number {
  let f = partsFmt.get(tz);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
    partsFmt.set(tz, f);
  }
  const p = f.formatToParts(new Date(t));
  const g = (k: string) => Number(p.find((x) => x.type === k)?.value ?? 0);
  return Date.UTC(g("year"), g("month") - 1, g("day"), g("hour"), g("minute"), g("second")) - Math.floor(t / 1000) * 1000;
}

/** Every valid UTC offset (ms) for a wall time "YYYY-MM-DDTHH:MM" in `tz`: one normally, two in a
 *  repeated hour, none in a skipped one. */
export function wallOffsets(wall: string, tz: string): number[] {
  const naive = Date.parse(`${wall}:00Z`);
  if (Number.isNaN(naive)) return [];
  const cands = new Set([offsetAt(tz, naive - 36e5 * 14), offsetAt(tz, naive), offsetAt(tz, naive + 36e5 * 14)]);
  return [...cands].filter((o) => offsetAt(tz, naive - o) === o).sort((a, b) => b - a);
}

/** The first instant of a wall time in `tz` (the earlier one if repeated; the shifted one if
 *  skipped), as UTC ms. */
export function wallToUtc(wall: string, tz: string): number {
  const naive = Date.parse(`${wall}:00Z`);
  const offs = wallOffsets(wall, tz);
  if (offs.length) return naive - (offs[0] as number);
  return naive - offsetAt(tz, naive);
}

export const offsetText = (ms: number) => {
  const m = Math.round(ms / 60000);
  const a = Math.abs(m);
  return `${m < 0 ? "-" : "+"}${String(Math.floor(a / 60)).padStart(2, "0")}:${String(a % 60).padStart(2, "0")}`;
};

export const isoZ = (t: number) => new Date(t).toISOString().replace(".000Z", "Z");

/** Inclusive calendar days in the display zone as the API's half-open UTC bounds. */
export function scopeBounds(s: Pick<CaseScope, "from" | "to" | "tz">): { start?: string; end?: string } {
  const out: { start?: string; end?: string } = {};
  if (s.from) out.start = isoZ(wallToUtc(`${s.from}T00:00`, s.tz));
  if (s.to) {
    const d = new Date(`${s.to}T00:00:00Z`);
    d.setUTCDate(d.getUTCDate() + 1);
    out.end = isoZ(wallToUtc(`${d.toISOString().slice(0, 10)}T00:00`, s.tz));
  }
  return out;
}

/** The calendar day (display zone) of a UTC instant, "YYYY-MM-DD". */
export function localDay(t: number, tz: string): string {
  return new Date(t + offsetAt(tz, t)).toISOString().slice(0, 10);
}

const fmts = new Map<string, Intl.DateTimeFormat>();
const HM = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" } as const;
const FMT: Record<"day" | "time" | "dt" | "dts", Intl.DateTimeFormatOptions> = {
  day: { day: "numeric", month: "short", year: "numeric" },
  time: HM,
  dt: { day: "numeric", month: "short", year: "numeric", ...HM },
  dts: { day: "numeric", month: "short", ...HM },
};
function fmt(kind: "day" | "time" | "dt" | "dts", tz: string): Intl.DateTimeFormat {
  const key = `${kind}|${tz}`;
  let f = fmts.get(key);
  if (!f) {
    f = new Intl.DateTimeFormat("en-GB", { ...FMT[kind], timeZone: tz });
    fmts.set(key, f);
  }
  return f;
}
export const fmtDay = (t: string | number, tz: string) => fmt("day", tz).format(new Date(t));
export const fmtTime = (t: string | number, tz: string) => fmt("time", tz).format(new Date(t));
export const fmtDateTime = (t: string | number, tz: string) => fmt("dt", tz).format(new Date(t));
export const fmtShort = (t: string | number, tz: string) => fmt("dts", tz).format(new Date(t));
/** A zone's short name for labels ("UTC", "Europe/London"). */
export const zoneName = (tz: string) => tz.replace(/_/g, " ");

/** IANA zones the browser knows, UTC first. */
export function zoneList(): string[] {
  const all = (Intl as unknown as { supportedValuesOf?: (k: string) => string[] }).supportedValuesOf?.("timeZone") ?? [];
  return ["UTC", ...all.filter((z) => z !== "UTC" && ZONE.test(z))];
}

/** A duration in plain words: "3 min", "1 h 20 min", "2 d 4 h". */
export function durText(seconds: number): string {
  const s = Math.round(seconds);
  if (s < 60) return `${s} s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 48) return m % 60 ? `${h} h ${m % 60} min` : `${h} h`;
  const d = Math.floor(h / 24);
  return h % 24 ? `${d} d ${h % 24} h` : `${d} d`;
}
