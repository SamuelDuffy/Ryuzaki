// Skeptical reviewer (A7): the request for POST /v1/plan-review, built from what the workspace
// already shows about the chosen pair. Structure only: exhibit ids, file and account names,
// counts, dates, kinds of writing, cleaning counts and alias links. Never message text.

import type { AliasLink } from "./aliases";
import type { PlanReviewRequest } from "./api/types";
import {
  WS_TO_API_REGISTER,
  findAccount,
  type Account,
  type CaseFile,
  type Register,
  type SideRef,
  type WsRules,
} from "./demo/caseWorkspace";

type ApiRegister = PlanReviewRequest["known"]["writing_register"];

function apiRegister(r: Register): ApiRegister {
  const mapped = WS_TO_API_REGISTER[r];
  if (mapped) return mapped as ApiRegister;
  return r === "essay" ? "essay" : r === "none" ? "unknown" : "other";
}

function side(file: CaseFile, account: Account): PlanReviewRequest["known"] {
  return {
    file_id: file.id,
    file_name: file.name,
    account: account.name,
    n_messages: account.messages,
    first_message_date: account.first ?? null,
    last_message_date: account.last ?? null,
    writing_register: apiRegister(file.register),
    // Fixtures carry a fixed kind of writing; only an upload's format guess is "unchecked".
    register_checked: file.registerSource !== "format",
    file_n_messages: file.facts?.n_messages ?? null,
    file_excluded: file.excluded ?? {},
    file_accounts: [...file.accounts, ...(file.smallAccounts ?? [])].map((a) => a.name),
  };
}

/** The review request for a pair, or null until both sides are chosen and differ. */
export function reviewRequest(
  known: SideRef | null,
  questioned: SideRef | null,
  files: CaseFile[],
  rules: WsRules,
  links: AliasLink[],
  opts: { source: "proposal" | "question"; phrase?: boolean; caseId?: string },
): PlanReviewRequest | null {
  const K = findAccount(known, files);
  const Q = findAccount(questioned, files);
  if (!K || !Q || (K.file.id === Q.file.id && K.account.name === Q.account.name)) return null;
  const rule = rules.byRegister[Q.file.register] ?? rules.byRegister[K.file.register];
  return {
    known: side(K.file, K.account),
    questioned: side(Q.file, Q.account),
    links: links.map((l) => ({
      a: { file_id: l.a.fileId, account: l.a.account },
      b: { file_id: l.b.fileId, account: l.b.account },
      // The basis code only: the examiner's note stays in the case.
      basis: l.basis ?? null,
    })),
    min_known: rule?.minKnown ?? null,
    min_questioned: rule?.minQuestioned ?? null,
    phrase: opts.phrase ?? false,
    source: opts.source,
    ...(opts.caseId ? { case_id: opts.caseId } : {}),
  };
}
