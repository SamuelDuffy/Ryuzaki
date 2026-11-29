/**
 * Case workspace mock: synthetic case files and the pre-comparison checks.
 *
 * Everything here is FICTIONAL (accounts, addresses, counts, hashes). The size rules mirror the
 * deployed profile `profile-luar-2c424d74` (artifacts/models/profile-luar-2c424d74.json):
 * known 10..25 messages used (SMS 10..50), questioned >= 5 for a conclusion, and the IRC
 * band (>= 100 known and >= 10 questioned; known used 100, questioned up to 100). Long-form
 * prose has no calibration. These are configuration, not metrics: no error rate is shown.
 * When this screen is wired to the API, these rules must come from the profile, not here.
 */

export type Register = "chat" | "email" | "sms" | "forum" | "essay" | "none";

export interface RegisterInfo {
  label: string;
  /** Formats that usually land in this kind of writing (the register gate decides per file). */
  examples: string;
  calibration: string;
  supported: boolean;
  maxKnown: number;
  maxQuestioned: number;
}

export const REGISTERS: Record<Register, RegisterInfo> = {
  chat: {
    label: "Chat", examples: "Discord, Slack, IRC", supported: true, maxKnown: 25, maxQuestioned: 25,
    calibration: "Measured on Ubuntu IRC users. A result says how this pair compares with the differences between those users; a very different community may behave differently.",
  },
  email: {
    label: "Email", examples: "mailboxes, single emails", supported: true, maxKnown: 25, maxQuestioned: 25,
    calibration: "Measured on Enron email senders. A result says how this pair compares with the differences between those senders; other workplaces may behave differently.",
  },
  sms: {
    label: "Text messages", examples: "SMS, WhatsApp, Telegram", supported: true, maxKnown: 50, maxQuestioned: 50,
    calibration: "Measured on the NUS SMS corpus. A result says how this pair compares with the differences between those writers; other groups may behave differently.",
  },
  forum: {
    label: "Forum posts", examples: "Reddit, web forums", supported: true, maxKnown: 25, maxQuestioned: 25,
    calibration: "Measured on Reddit users. A result says how this pair compares with the differences between those users; other forums may behave differently.",
  },
  essay: { label: "Long-form prose", examples: "documents, statements", calibration: "None for this kind of writing.", supported: false, maxKnown: 0, maxQuestioned: 0 },
  none: { label: "Unknown", examples: "", calibration: "None until the file is imported.", supported: false, maxKnown: 0, maxQuestioned: 0 },
};

export const MIN_KNOWN = 10;
export const MIN_QUESTIONED = 5;
export const BAND = { register: "chat" as Register, minKnown: 100, minQuestioned: 10, maxKnown: 100, maxQuestioned: 100 };
/** Ruler marks, in messages: questioned minimum, known minimum, default cap, large-sample chat. */
export const RULER_MARKS = [MIN_QUESTIONED, MIN_KNOWN, 25, BAND.minKnown];

export interface Account {
  name: string;
  messages: number;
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
  /** Accounts below the questioned minimum: listed only on request. */
  smallAccounts?: Account[];
  problem?: { title: string; text: string; action: string };
}

export const CASE_TITLE = "Harbor Crew inquiry";

export const FILES: CaseFile[] = [
  {
    id: "E1", name: "harbor-crew.json", format: "Discord export", size: "2.1 MB", register: "chat",
    covers: "3 channels, 14 accounts, 2 Mar to 18 Jun 2024",
    cleaning: "Skipped 2 bot accounts and 318 lines of pasted code. Removed 1,204 links.",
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
    cleaning: "Removed 4 quoted posts and 11 links.",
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

export function findAccount(ref: SideRef | null): { file: CaseFile; account: Account } | null {
  if (!ref) return null;
  const file = FILES.find((f) => f.id === ref.fileId);
  const account = file?.accounts.find((a) => a.name === ref.account);
  return file && account ? { file, account } : null;
}

export function isUsableFile(f: CaseFile): boolean {
  return REGISTERS[f.register].supported;
}

export function roleOf(a: Account): string {
  if (a.messages < MIN_QUESTIONED) return "Too few to use";
  if (a.messages < MIN_KNOWN) return "Questioned only";
  return "Either side";
}

/** The sampling rule for one kind of writing, in one sentence. */
export function usesRule(r: Register): string {
  const info = REGISTERS[r];
  if (!info.supported) return "Not used in comparisons.";
  const base = `Up to ${info.maxKnown} known and ${info.maxQuestioned} questioned messages, sampled evenly. Needs at least ${MIN_KNOWN} known and ${MIN_QUESTIONED} questioned.`;
  return r === BAND.register
    ? `${base} With ${BAND.minKnown}+ known and ${BAND.minQuestioned}+ questioned, a separate large-sample calibration uses ${BAND.maxKnown} known and up to ${BAND.maxQuestioned} questioned.`
    : base;
}

function used(n: number, max: number): string {
  return n > max ? `${max} are used, sampled evenly` : `all ${n} are used`;
}

/** The checks shown before Compare. Mirrors the API's gate order; AI-text and topic run later. */
export function checkPair(known: SideRef | null, questioned: SideRef | null): Check[] {
  const K = findAccount(known);
  const Q = findAccount(questioned);
  const out: Check[] = [];
  if (!Q) out.push({ tone: "todo", text: "Choose the questioned writing: an account whose authorship is in doubt." });
  if (!K) out.push({ tone: "todo", text: "Choose the known writing: an account you know the candidate wrote." });
  if (!K || !Q) return out;

  const ok = (text: string) => out.push({ tone: "ok", text });
  const problem = (text: string) => out.push({ tone: "problem", text });
  const rk = REGISTERS[K.file.register];
  const rq = REGISTERS[Q.file.register];
  if (K.file.register !== Q.file.register) {
    const same = FILES.filter((f) => f.register === Q.file.register && f.id !== Q.file.id);
    const where = same.length
      ? `Other ${rq.label.toLowerCase()} in this case: ${same.map((f) => `${f.id} (${f.name})`).join(", ")}.`
      : `No other file in this case holds ${rq.label.toLowerCase()}; collect some from the candidate.`;
    problem(
      `Different kinds of writing: ${rq.label.toLowerCase()} questioned, ${rk.label.toLowerCase()} known. People write differently in each, and Ryuzaki is only validated within one kind. Find known ${rq.label.toLowerCase()} (${rq.examples}) from the candidate. ${where}`,
    );
  } else {
    ok(`Same kind of writing on both sides: ${rk.label.toLowerCase()}.`);
  }
  const kn = K.account.messages;
  const qn = Q.account.messages;
  const band =
    K.file.register === BAND.register && Q.file.register === BAND.register && kn >= BAND.minKnown && qn >= BAND.minQuestioned;
  if (qn < MIN_QUESTIONED) problem(`Questioned side has ${qn} messages; at least ${MIN_QUESTIONED} are needed for a conclusion.`);
  else ok(`Questioned side: ${qn} messages; ${used(qn, band ? BAND.maxQuestioned : rq.maxQuestioned)}.`);
  if (kn < MIN_KNOWN) problem(`Known side has ${kn} messages; at least ${MIN_KNOWN} are needed. Add more of the candidate’s writing.`);
  else if (band) ok(`Known side: ${kn} messages, enough for the large-sample chat calibration; ${used(kn, BAND.maxKnown)}.`);
  else ok(`Known side: ${kn} messages; ${used(kn, rk.maxKnown)}.`);
  return out;
}

/** Ruler position (0..100%) on a square-root scale capped at 400 messages. */
export function rulerPos(n: number): number {
  return Math.sqrt(Math.min(n, 400) / 400) * 100;
}
