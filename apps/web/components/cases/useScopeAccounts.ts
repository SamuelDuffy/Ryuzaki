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
        for (const a of p.accounts)
          list.push({ ref: a.account.account.account_ref, label: a.account.label, fileId: a.account.file_id, n: a.n_records });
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
