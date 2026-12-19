"use client";

// Every account of the case's exhibits for the scope sidebar (labels, exhibit-scoped refs and
// message counts; never text), from the communications accounts route, a page of 200 at a time.
import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import type { ScopeAccount } from "./workspace";

/** The sidebar reads at most this many pages of 200 accounts. */
const ACCOUNT_PAGES = 5;

export function useScopeAccounts(caseId: string, epoch: number, nFiles: number) {
  const [accounts, setAccounts] = useState<{ list: ScopeAccount[]; capped: boolean } | null>(null);
  useEffect(() => {
    if (!caseId || !nFiles) {
      setAccounts(null);
      return;
    }
    const run = { live: true };
    (async () => {
      const snapshot = (await api.evidenceEvents(caseId, { limit: 1 })).snapshot.snapshot_id;
      const list: ScopeAccount[] = [];
      let cursor: string | undefined;
      let pages = 0;
      do {
        const p = await api.communicationAccounts(caseId, { snapshotId: snapshot, limit: 200, cursor });
        // An older API or a stub may leave the basis out: then nothing is marked.
        const basis = (p as { identity_basis?: Record<string, string> }).identity_basis ?? {};
        for (const a of p.accounts)
          list.push({
            ref: a.account.account.account_ref,
            label: a.account.label,
            fileId: a.account.file_id,
            n: a.n_records,
            nameOnly: basis[a.account.account.account_ref] === "display_name_only",
          });
        cursor = p.next_cursor ?? undefined;
        pages += 1;
      } while (cursor && pages < ACCOUNT_PAGES);
      const order = (f: string) => Number(f.slice(1));
      list.sort((a, b) => order(a.fileId) - order(b.fileId) || a.label.localeCompare(b.label) || a.ref.localeCompare(b.ref));
      if (run.live) setAccounts({ list, capped: !!cursor });
    })().catch(() => {
      if (run.live) setAccounts(null); // the module panels report the problem
    });
    return () => {
      run.live = false;
    };
  }, [caseId, epoch, nFiles]);
  return accounts;
}

/** Records per exhibit, summed over its accounts: the count every module works on (media
 *  placeholders included). Null while the accounts are read, or when the list was capped. */
export function recordsByFile(accounts: { list: ScopeAccount[]; capped: boolean } | null): Map<string, number> | null {
  if (!accounts || accounts.capped) return null;
  const out = new Map<string, number>();
  for (const a of accounts.list) out.set(a.fileId, (out.get(a.fileId) ?? 0) + a.n);
  return out;
}
