import type { FieldMapping, FileStructure } from "../api/types";

/**
 * Case workspace mock: synthetic case files and the pre-comparison checks.
 *
 * The demo FILES are FICTIONAL (accounts, addresses, counts, hashes). The rules come from the
 * deployed profile via GET /v1/models/{profile}/rules (`rulesFromProfile`). DEMO_RULES is a
 * labelled copy of profile-luar-2c424d74's rules, used only when the service isn't running.
 * They are configuration, not metrics: no error rate is shown here.
 */

export type Register = "chat" | "email" | "sms" | "forum" | "essay" | "other" | "none";

export interface RegisterInfo {
  label: string;
  /** Formats that usually land in this kind of writing (the register gate decides per file). */
  examples: string;
  calibration: string;
}

export const REGISTERS: Record<Register, RegisterInfo> = {
  chat: {
    label: "Chat", examples: "Discord, Slack, IRC",
    calibration: "Measured on Ubuntu IRC users. A result says how this pair compares with the differences between those users; a very different community may behave differently.",
  },
  email: {
    label: "Email", examples: "mailboxes, single emails",
    calibration: "Measured on Enron email senders. A result says how this pair compares with the differences between those senders; other workplaces may behave differently.",
  },
  sms: {
    label: "Text messages", examples: "SMS, WhatsApp, Telegram",
    calibration: "Measured on the NUS SMS corpus. A result says how this pair compares with the differences between those writers; other groups may behave differently.",
  },
  forum: {
    label: "Forum posts", examples: "Reddit, web forums",
    calibration: "Measured on Reddit users. A result says how this pair compares with the differences between those users; other forums may behave differently.",
  },
  essay: { label: "Long-form prose", examples: "documents, statements", calibration: "None for this kind of writing." },
  other: { label: "Another kind of writing", examples: "", calibration: "None for this kind of writing." },
  none: { label: "Unknown", examples: "", calibration: "None until the file is imported." },
};

export interface SizeBand {
  minKnown: number;
  minQuestioned: number;
  maxKnown: number;
  maxQuestioned: number;
  population: string;
}

export interface RegisterRule {
  population: string;
  minKnown: number;
  minQuestioned: number;
  maxKnown: number;
  maxQuestioned: number;
  band?: SizeBand;
}

export interface WsRules {
  /** "profile": served by the API from the deployed profile; "demo": built-in copy. */
  source: "profile" | "demo";
  profile: string;
  version: string;
  byRegister: Partial<Record<Register, RegisterRule>>;
  /** W6: declared-only "technical email" (software-project mailing lists). Never detected from
   *  the writing; the examiner declares it per comparison, when both sides are email. */
  technicalEmail?: RegisterRule;
}

/** What the examiner can declare for one comparison (sent as writing_register). */
export type Declared = "email_technical" | null;
export const TECHNICAL_EMAIL = {
  label: "Technical email",
  examples: "software-project mailing lists",
  calibration: "Measured on Apache Software Foundation mailing-list writers. A result says how this pair compares with the differences between those writers; other technical communities may behave differently.",
} as const;

const std = (population: string, max = 25): RegisterRule => ({
  population, minKnown: 10, minQuestioned: 5, maxKnown: max, maxQuestioned: max,
});

/** Copy of profile-luar-2c424d74's rules (checked against the bundle 2026-11-29). */
export const DEMO_RULES: WsRules = {
  source: "demo",
  profile: "demo copy",
  version: "profile-luar-2c424d74 (copy)",
  byRegister: {
    chat: {
      ...std("ubuntu_irc val calibration-half nicks"),
      band: { minKnown: 100, minQuestioned: 10, maxKnown: 100, maxQuestioned: 100, population: "ubuntu_irc val calibration-half nicks (100 known messages)" },
    },
    email: std("enron_email val calibration-half authors (adaptation split, quote rules v2)"),
    sms: std("nus_sms_corpus val calibration-half authors", 50),
    forum: std("convokit_subreddit val calibration-half authors"),
  },
};

/** The API's register names (irc = chat) to the workspace's. */
const API_REGISTER: Record<string, Register> = { irc: "chat", sms: "sms", email: "email", forum: "forum" };
export const WS_TO_API_REGISTER: Partial<Record<Register, string>> = { chat: "irc", sms: "sms", email: "email", forum: "forum" };
/** Every register the API's register gate can name, to the workspace's (uncalibrated ones too). */
const GATE_REGISTER: Record<string, Register> = { ...API_REGISTER, essay: "essay", wiki_article: "essay", wiki_talk: "other" };

/** Rules as served by GET /v1/models/{profile}/rules. */
export function rulesFromProfile(p: {
  model_profile: string;
  model_version: string;
  registers: Record<string, { calibration_population: string; min_known: number; min_questioned: number; max_known_used: number; max_questioned_used: number; bands: { min_known: number; min_questioned: number; max_known_used: number; max_questioned_used: number; calibration_population: string }[] }>;
}): WsRules {
  const byRegister: Partial<Record<Register, RegisterRule>> = {};
  for (const [name, r] of Object.entries(p.registers)) {
    const reg = API_REGISTER[name];
    if (!reg) continue;
    const b = r.bands[0];
    byRegister[reg] = {
      population: r.calibration_population,
      minKnown: r.min_known,
      minQuestioned: r.min_questioned,
      maxKnown: r.max_known_used,
      maxQuestioned: r.max_questioned_used,
      ...(b ? { band: { minKnown: b.min_known, minQuestioned: b.min_questioned, maxKnown: b.max_known_used, maxQuestioned: b.max_questioned_used, population: b.calibration_population } } : {}),
    };
  }
  const t = p.registers.email_technical;
  return {
    source: "profile",
    profile: p.model_profile,
    version: p.model_version,
    byRegister,
    ...(t
      ? { technicalEmail: { population: t.calibration_population, minKnown: t.min_known, minQuestioned: t.min_questioned, maxKnown: t.max_known_used, maxQuestioned: t.max_questioned_used } }
      : {}),
  };
}

/** Ruler marks for one kind of writing: questioned minimum, known minimum, default cap, band. */
export function rulerMarks(r: RegisterRule | undefined): number[] {
  const rr = r ?? DEMO_RULES.byRegister.chat!;
  return [...new Set([rr.minQuestioned, rr.minKnown, rr.maxKnown, ...(rr.band ? [rr.band.minKnown] : [])])].sort((a, b) => a - b);
}

export interface Account {
  name: string;
  messages: number;
  /** Uploads only: dates (YYYY-MM-DD, UTC) of the account's first and last usable message. */
  first?: string;
  last?: string;
}

export interface CaseFile {
  id: string;
  name: string;
  format: string;
  size: string;
  register: Register;
  covers: string;
  cleaning: string;
  sha256: string;
  added: string;
  accounts: Account[];
  /** "fixture": synthetic demo data. "upload": read by the API. */
  origin?: "fixture" | "upload";
  /** Uploads only. "gate": the deployed register gate read the file's writing. "format": the
   *  gate gave no verdict, so the register is a guess from the file format. */
  registerSource?: "gate" | "format";
  /** Uploads only: plain-language note shown next to the kind of writing. */
  registerNote?: string;
  /** Accounts below the questioned minimum: listed only on request. */
  smallAccounts?: Account[];
  problem?: { title: string; text: string; action: string };
  /** Uploads only: the facts the local assistant may describe (counts and dates, no names). */
  facts?: FileFacts;
  /** Uploads only: messages left out of the whole file, by reason (parse-preview counts). */
  excluded?: Record<string, number>;
  /** F7b: a records file whose format isn't recognised, waiting for a field mapping. */
  structure?: FileStructure;
  /** F7b: the approved field mapping the file is read with. */
  mapping?: FieldMapping | null;
}

/** The body of POST /v1/describe: what the card already shows, as counts. No account names,
 *  no file name, no message text. */
export interface FileFacts {
  format: string;
  kind_of_writing: string;
  kind_of_writing_checked: boolean;
  n_accounts: number;
  n_messages: number;
  /** Largest first. */
  account_message_counts: number[];
  first_message_date: string | null;
  last_message_date: string | null;
}

export const CASE_TITLE = "Harbor Crew inquiry";

export const FILES: CaseFile[] = [
  {
    id: "E1", name: "harbor-crew.json", format: "Discord export", size: "2.1 MB", register: "chat",
    covers: "3 channels, 14 accounts, 2 Mar to 18 Jun 2024",
    cleaning: "Skipped 2 bot accounts and 318 lines of pasted code.",
    sha256: "3f9a 61c0 de4b 7712 …", added: "29 Nov 2026, 14:02",
    accounts: [
      { name: "wrenfield", messages: 412 }, { name: "k_osei", messages: 188 },
      { name: "mothlight", messages: 141 }, { name: "dovetail", messages: 64 },
      { name: "saltmarsh", messages: 22 }, { name: "pip", messages: 8 },
    ],
    smallAccounts: [
      { name: "ferrous", messages: 4 }, { name: "ostrander", messages: 3 }, { name: "lumen_", messages: 3 },
      { name: "quietcove", messages: 2 }, { name: "b-roll", messages: 2 }, { name: "tamsin", messages: 1 },
      { name: "nightjar", messages: 1 }, { name: "olu", messages: 1 },
    ],
  },
  {
    id: "E2", name: "osei-sent.mbox", format: "Email mailbox", size: "4.7 MB", register: "email",
    covers: "1 sender, 37 sent messages, Jan 2023 to May 2024",
    cleaning: "Removed quoted replies (41% of the text), signatures and 3 forwards.",
    sha256: "b20e 9c47 01fa 5d38 …", added: "29 Nov 2026, 14:03",
    accounts: [{ name: "kofi.osei@example.org", messages: 37 }],
  },
  {
    id: "E3", name: "tipline-chat.txt", format: "WhatsApp export", size: "96 KB", register: "sms",
    covers: "2 participants, 79 messages, 11 to 30 Apr 2024",
    cleaning: "Skipped 6 media placeholders and 2 deleted messages.",
    sha256: "7c11 e8b2 93d0 a4f6 …", added: "29 Nov 2026, 14:03",
    accounts: [{ name: "Dee", messages: 56 }, { name: "M", messages: 23 }],
  },
  {
    id: "E4", name: "forum-posts.csv", format: "CSV with a field mapping", size: "210 KB", register: "forum",
    covers: "1 account, 19 posts, 2022 to 2024",
    cleaning: "Removed 4 quoted posts.",
    sha256: "e4d7 0a19 c6b5 2e80 …", added: "29 Nov 2026, 14:05",
    accounts: [{ name: "mothlight_", messages: 19 }],
  },
  {
    id: "E5", name: "statement-draft.docx", format: "Word document", size: "38 KB", register: "essay",
    covers: "1 document, about 2,300 words", cleaning: "Nothing removed.",
    sha256: "91be 47f3 0d2c 86a1 …", added: "29 Nov 2026, 14:06", accounts: [],
    problem: {
      title: "Can’t be compared",
      text: "This is long-form prose. Ryuzaki has no validated calibration for it, so any result would be a guess. It stays in the case as context.",
      action: "",
    },
  },
  {
    id: "E6", name: "phone-backup.zip", format: "Unrecognised archive", size: "18.4 MB", register: "none",
    covers: "Not imported", cleaning: "Not imported.",
    sha256: "05aa d93e 6f71 b2c4 …", added: "29 Nov 2026, 14:06", accounts: [],
    problem: {
      title: "Needs extracting first",
      text: "This looks like a phone backup, not a message export. Extract the messaging databases with your extraction tool (for example WhatsApp’s msgstore.db or iOS sms.db) and add those files.",
      action: "Add extracted files",
    },
  },
];

export interface SideRef {
  fileId: string;
  account: string;
}

export interface Check {
  tone: "ok" | "problem" | "todo";
  text: string;
}

export function findAccount(
  ref: SideRef | null,
  files: CaseFile[] = FILES,
): { file: CaseFile; account: Account } | null {
  if (!ref) return null;
  const file = files.find((f) => f.id === ref.fileId);
  const account = file?.accounts.find((a) => a.name === ref.account);
  return file && account ? { file, account } : null;
}

export function isUsableFile(f: CaseFile, rules: WsRules = DEMO_RULES): boolean {
  return rules.byRegister[f.register] !== undefined;
}

export function roleOf(a: Account, r: RegisterRule | undefined): string {
  if (!r) return "Not comparable";
  if (a.messages < r.minQuestioned) return "Too few to use";
  if (a.messages < r.minKnown) return "Questioned only";
  return "Either side";
}

/** The sampling rule for one kind of writing, in one sentence. */
export function usesRule(reg: Register, rules: WsRules = DEMO_RULES): string {
  const r = rules.byRegister[reg];
  if (!r) return "Not used in comparisons.";
  const base = `Up to ${r.maxKnown} known and ${r.maxQuestioned} questioned messages, sampled evenly. Needs at least ${r.minKnown} known and ${r.minQuestioned} questioned.`;
  return r.band
    ? `${base} With ${r.band.minKnown}+ known and ${r.band.minQuestioned}+ questioned, a separate large-sample calibration uses ${r.band.maxKnown} known and up to ${r.band.maxQuestioned} questioned.`
    : base;
}

function used(n: number, max: number): string {
  return n > max ? `${max} are used, sampled evenly` : `all ${n} are used`;
}

/** True when the examiner may declare "technical email" for this pair: both chosen accounts are in
 *  email files and the deployed profile has that calibration. */
export function canDeclareTechnical(
  known: SideRef | null,
  questioned: SideRef | null,
  files: CaseFile[] = FILES,
  rules: WsRules = DEMO_RULES,
): boolean {
  const K = findAccount(known, files);
  const Q = findAccount(questioned, files);
  return !!rules.technicalEmail && K?.file.register === "email" && Q?.file.register === "email";
}

/** The checks shown before Compare. Mirrors the API's gate order; AI-text and topic run later. */
export function checkPair(
  known: SideRef | null,
  questioned: SideRef | null,
  files: CaseFile[] = FILES,
  rules: WsRules = DEMO_RULES,
  declared: Declared = null,
): Check[] {
  const technical = declared === "email_technical" && canDeclareTechnical(known, questioned, files, rules);
  const K = findAccount(known, files);
  const Q = findAccount(questioned, files);
  const out: Check[] = [];
  if (!Q) out.push({ tone: "todo", text: "Choose the questioned writing: an account whose authorship is in doubt." });
  if (!K) out.push({ tone: "todo", text: "Choose the known writing: an account you know the candidate wrote." });
  if (!K || !Q) return out;

  const ok = (text: string) => out.push({ tone: "ok", text });
  const problem = (text: string) => out.push({ tone: "problem", text });
  const rk = REGISTERS[K.file.register];
  const rq = REGISTERS[Q.file.register];
  if (K.file.register !== Q.file.register) {
    const same = files.filter((f) => f.register === Q.file.register && f.id !== Q.file.id);
    const where = same.length
      ? `Other ${rq.label.toLowerCase()} in this case: ${same.map((f) => `${f.id} (${f.name})`).join(", ")}.`
      : `No other file in this case holds ${rq.label.toLowerCase()}; collect some from the candidate.`;
    problem(
      `Different kinds of writing: ${rq.label.toLowerCase()} questioned, ${rk.label.toLowerCase()} known. People write differently in each, and Ryuzaki is only validated within one kind. Find known ${rq.label.toLowerCase()} (${rq.examples}) from the candidate. ${where}`,
    );
  } else {
    ok(
      technical
        ? "Same kind of writing on both sides: technical email (declared by you)."
        : `Same kind of writing on both sides: ${rk.label.toLowerCase()}.`,
    );
  }
  const kn = K.account.messages;
  const qn = Q.account.messages;
  const rule = technical
    ? rules.technicalEmail
    : (rules.byRegister[Q.file.register] ?? rules.byRegister[K.file.register]);
  if (!rule) {
    problem(`No calibration for ${rq.label.toLowerCase()} in this profile.`);
    return out;
  }
  const b = K.file.register === Q.file.register ? rule.band : undefined;
  const band = !!b && kn >= b.minKnown && qn >= b.minQuestioned;
  if (qn < rule.minQuestioned) problem(`Questioned side has ${qn} messages; at least ${rule.minQuestioned} are needed for a conclusion.`);
  else ok(`Questioned side: ${qn} messages; ${used(qn, band && b ? b.maxQuestioned : rule.maxQuestioned)}.`);
  if (kn < rule.minKnown) problem(`Known side has ${kn} messages; at least ${rule.minKnown} are needed. Add more of the candidate’s writing.`);
  else if (band && b) ok(`Known side: ${kn} messages, enough for the large-sample calibration; ${used(kn, b.maxKnown)}.`);
  else ok(`Known side: ${kn} messages; ${used(kn, rule.maxKnown)}.`);
  return out;
}

export interface Alternative {
  ref: SideRef;
  file: CaseFile;
  account: Account;
}

/** When the chosen pair fails a check, accounts that would pass on the blocked side, keeping
 *  the other side as it is. Deterministic: each one is run through `checkPair` and kept only if
 *  it has no problems. The questioned side is the question, so it is kept whenever changing the
 *  known side can fix the pair; only when no known account could does it suggest questioned
 *  accounts. Same name as the current choice first, then other files, then more messages. */
export function suggestAlternatives(
  known: SideRef | null,
  questioned: SideRef | null,
  files: CaseFile[] = FILES,
  rules: WsRules = DEMO_RULES,
  limit = 3,
): { side: "known" | "questioned"; options: Alternative[] } | null {
  if (!known || !questioned) return null;
  if (!checkPair(known, questioned, files, rules).some((c) => c.tone === "problem")) return null;
  const passes = (k: SideRef, q: SideRef) =>
    !checkPair(k, q, files, rules).some((c) => c.tone === "problem");
  const rank = (current: SideRef, fixed: SideRef) => (a: Alternative, b: Alternative) => {
    const key = (x: Alternative) => [
      x.account.name.toLowerCase() === current.account.toLowerCase() ? 0 : 1,
      x.file.id === fixed.fileId ? 1 : 0,
      -x.account.messages,
    ];
    const ka = key(a), kb = key(b);
    for (let i = 0; i < ka.length; i++) if (ka[i] !== kb[i]) return ka[i] - kb[i];
    return a.file.id.localeCompare(b.file.id) || a.account.name.localeCompare(b.account.name);
  };
  const all: Alternative[] = files.flatMap((file) =>
    file.accounts.map((account) => ({ ref: { fileId: file.id, account: account.name }, file, account })),
  );
  const differs = (x: Alternative, r: SideRef) => !(x.ref.fileId === r.fileId && x.ref.account === r.account);
  const forKnown = all.filter((x) => differs(x, questioned) && differs(x, known) && passes(x.ref, questioned));
  if (forKnown.length) return { side: "known", options: forKnown.sort(rank(known, questioned)).slice(0, limit) };
  const forQ = all.filter((x) => differs(x, known) && differs(x, questioned) && passes(known, x.ref));
  return forQ.length ? { side: "questioned", options: forQ.sort(rank(questioned, known)).slice(0, limit) } : null;
}

/** Ruler position (0..100%) on a square-root scale capped at 400 messages. */
export function rulerPos(n: number): number {
  return Math.sqrt(Math.min(n, 400) / 400) * 100;
}

/** What the API's /v1/parse-preview returns that the workspace uses (no message text). */
export interface PreviewLike {
  format: string;
  sha256: string;
  n_bytes: number;
  n_messages: number;
  n_unparsed_lines: number;
  excluded_reason_counts: Record<string, number>;
  speakers: { speaker: string; n_messages: number; first_message_utc?: string | null; last_message_utc?: string | null }[];
  /** `mapped` files only (F7b). */
  mapping?: FieldMapping | null;
  /** The deployed register gate's reading of the whole file (absent from older APIs). */
  register_check?: {
    status: "detected" | "unknown" | "unavailable";
    writing_register: string | null;
    reason: string | null;
    n_messages: number;
    min_messages: number;
  };
}

/** The file's kind of writing: the register gate's verdict when it gave one, else the format's
 *  guess, labelled as a guess. */
function registerFor(p: PreviewLike, formatGuess: Register): Pick<CaseFile, "register" | "registerSource" | "registerNote"> {
  const v = p.register_check;
  if (v?.status === "detected" && v.writing_register) {
    return {
      register: GATE_REGISTER[v.writing_register] ?? "other",
      registerSource: "gate",
      registerNote: "read from the writing itself",
    };
  }
  const why =
    v?.status === "unknown"
      ? `too few messages to read the writing itself (${v.n_messages} of at least ${v.min_messages})`
      : v?.status === "unavailable"
        ? "the writing check isn’t available without the calibrated profile"
        : "checked when you compare";
  return { register: formatGuess, registerSource: "format", registerNote: `guessed from the format; ${why}` };
}

const FORMAT_INFO: Record<string, { label: string; register: Register }> = {
  whatsapp: { label: "WhatsApp export", register: "sms" },
  telegram: { label: "Telegram export", register: "sms" },
  discord: { label: "Discord export", register: "chat" },
  email: { label: "Email", register: "email" },
  txt: { label: "Chat log (.txt)", register: "chat" },
  json: { label: "Chat messages (.json)", register: "chat" },
  // No register guess for records: the register gate reads the writing, else it stays unknown.
  mapped: { label: "CSV or JSON with a field mapping", register: "other" },
};

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

const day = (iso: string) =>
  new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** Turn an API preview into a file card. Counts, dates and the register gate's verdict are the
 *  API's; without a verdict the register is a format guess (`registerSource: "format"`). */
export function fileFromPreview(
  id: string,
  name: string,
  p: PreviewLike,
  addedAt: Date,
  rules: WsRules = DEMO_RULES,
): CaseFile {
  const info = FORMAT_INFO[p.format] ?? { label: p.format, register: "chat" as Register };
  const reg = registerFor(p, info.register);
  const minQ = rules.byRegister[reg.register]?.minQuestioned ?? 5;
  const all: Account[] = p.speakers.map((s) => ({
    name: s.speaker,
    messages: s.n_messages,
    ...(s.first_message_utc ? { first: s.first_message_utc.slice(0, 10) } : {}),
    ...(s.last_message_utc ? { last: s.last_message_utc.slice(0, 10) } : {}),
  }));
  const firsts = p.speakers.map((s) => s.first_message_utc).filter((x): x is string => !!x).sort();
  const lasts = p.speakers.map((s) => s.last_message_utc).filter((x): x is string => !!x).sort();
  const span = firsts.length && lasts.length ? `, ${day(firsts[0])} to ${day(lasts[lasts.length - 1])}` : "";
  const facts: FileFacts = {
    format: info.label,
    kind_of_writing: REGISTERS[reg.register].label,
    kind_of_writing_checked: reg.registerSource === "gate",
    n_accounts: all.length,
    n_messages: p.n_messages,
    account_message_counts: all.map((a) => a.messages).sort((a, b) => b - a).slice(0, 200),
    first_message_date: firsts.length && lasts.length ? firsts[0].slice(0, 10) : null,
    last_message_date: firsts.length && lasts.length ? lasts[lasts.length - 1].slice(0, 10) : null,
  };
  const excluded = Object.entries(p.excluded_reason_counts).map(([r, n]) => `${n} ${r.replaceAll("_", " ")}`);
  if (p.n_unparsed_lines)
    excluded.push(
      p.mapping
        ? // Mapped records: same wording as the mapping preview.
          `${p.n_unparsed_lines} record${p.n_unparsed_lines === 1 ? "" : "s"} with no author or no text`
        : `${p.n_unparsed_lines} line${p.n_unparsed_lines === 1 ? "" : "s"} not read (system notices or unreadable)`,
    );
  return {
    id,
    name,
    format: info.label,
    size: formatBytes(p.n_bytes),
    ...reg,
    origin: "upload",
    covers: `${all.length} account${all.length === 1 ? "" : "s"}, ${p.n_messages} messages${span}`,
    cleaning: excluded.length ? `Left out: ${excluded.join(", ")}.` : "Nothing left out.",
    sha256: p.sha256.slice(0, 16).replace(/(.{4})/g, "$1 ").trim() + " …",
    added: addedAt.toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }),
    accounts: all.filter((a) => a.messages >= minQ),
    smallAccounts: all.some((a) => a.messages < minQ) ? all.filter((a) => a.messages < minQ) : undefined,
    facts,
    excluded: { ...p.excluded_reason_counts },
    ...(p.mapping ? { mapping: p.mapping } : {}),
  };
}

/** A card for a records file (CSV / JSON) whose format isn't recognised: it waits for the
 *  examiner to map its fields (F7b). Nothing has been read from it yet. */
export function needsMappingFile(id: string, name: string, size: number, structure: FileStructure, addedAt: Date): CaseFile {
  return {
    ...unreadableFile(id, name, size, "", addedAt),
    format: "Records in an unrecognised format",
    structure,
    problem: {
      title: "Needs a field mapping",
      text: "Ryuzaki doesn’t recognise this file’s layout. Choose which fields hold the author and the message text below, preview the counts, then use the mapping.",
      action: "",
    },
  };
}

/** A card for a file the API could not read (or could not be reached for). */
export function unreadableFile(id: string, name: string, size: number, message: string, addedAt: Date): CaseFile {
  return {
    id, name, format: "Not read", size: formatBytes(size), register: "none", origin: "upload",
    covers: "Not imported", cleaning: "Not imported.", sha256: "not computed",
    added: addedAt.toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }),
    accounts: [],
    problem: { title: "Couldn’t read this file", text: message, action: "" },
  };
}
