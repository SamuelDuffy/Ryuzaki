"use client";

// The evidence inspector's Custody section (LE01, LE03): the custody items linked to the selected
// item's exhibit (holder, location, status, a transfer still awaiting receipt) and whether a legal
// hold keeps the case from deletion. Records are made in Processing > Custody and Holds; this
// section reads them only. Ids, parties and locations only, never evidence content.
import { useEffect, useState } from "react";
import Link from "next/link";
import { errorText } from "@/lib/api/client";
import { CONDITION_LABEL, custodyApi, lifecycleApi, type CustodyLog, type Lifecycle } from "@/lib/api/custody";
import { AvailabilityState, DataTable, Timestamp, type Column } from "@/components/ui";
import { StatusText } from "@/components/processing/CustodyPage";
import u from "@/components/ui/ui.module.css";

type Item = CustodyLog["items"][number];

export function CustodySection({ caseId, fileId, tz }: { caseId: string; fileId: string; tz: string }) {
  const [log, setLog] = useState<CustodyLog | null>(null);
  const [life, setLife] = useState<Lifecycle | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    Promise.all([custodyApi.log(caseId, fileId), lifecycleApi.holds(caseId)])
      .then(([l, h]) => {
        if (!live) return;
        setLog(l);
        setLife(h);
      })
      .catch((e) => live && setError(errorText(e, "Custody could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, fileId]);

  if (error) return <AvailabilityState kind="unavailable" inline title={error} />;
  if (!log || !life) return <p style={{ margin: 0, fontSize: "var(--fs-sm)", color: "var(--text-2)" }}>Reading custody…</p>;
  const cols: Column<Item>[] = [
    {
      id: "item",
      header: "Item",
      cell: (i) => (
        <Link className={u.link} href={`/lab/custody?case=${caseId}&item=${i.state.item_id}`}>
          {i.state.item_id}
        </Link>
      ),
      width: "52px",
    },
    { id: "holder", header: "Holder and location", cell: (i) => `${i.state.holder}, ${i.state.location}` },
    { id: "status", header: "Status", cell: (i) => <StatusText status={i.state.status} />, width: "140px" },
  ];
  const latest = log.items.reduce<string | null>((a, i) => (!a || i.state.last_event_at > a ? i.state.last_event_at : a), null);
  return (
    <div style={{ display: "grid", gap: 8, fontSize: "var(--fs-sm)" }} data-testid="custody-section">
      {life.n_active > 0 && (
        <p style={{ margin: 0 }} data-testid="hold-notice">
          Under {life.n_active === 1 ? "a legal hold" : `${life.n_active} legal holds`}: this exhibit and the case cannot be deleted.{" "}
          <Link className={u.link} href="/lab/holds">
            Holds
          </Link>
        </p>
      )}
      {log.items.length === 0 ? (
        <p style={{ margin: 0, color: "var(--text-2)" }}>
          No custody item is linked to {fileId}.{" "}
          <Link className={u.link} href="/lab/custody">
            Register one
          </Link>
        </p>
      ) : (
        <>
          <DataTable caption={`Custody items linked to ${fileId}`} hideCaption columns={cols} rows={log.items} rowKey={(i) => i.state.item_id} />
          {log.items.length === 1 && log.items[0] && <span style={{ color: "var(--text-2)" }}>Condition: {CONDITION_LABEL[log.items[0].state.condition]}</span>}
          {latest && (
            <span style={{ color: "var(--text-2)" }}>
              Last custody event <Timestamp value={latest} zone={tz} />
            </span>
          )}
        </>
      )}
    </div>
  );
}
