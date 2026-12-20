"use client";

// Connections > Other cases (XCASE): the case's correlation pool. Cross-case lookups are off until
// the case joins a named pool; "Seen in other cases" in Evidence then searches only the other
// cases that joined the same pool, comparing file hashes, account ids and email addresses (never
// message text). Joining, switching and leaving are audited. A member row opens in the inspector.
import { useEffect, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import { correlationApi, type CorrelationPoolState } from "@/lib/api/correlation";
import { useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, ButtonLink, DataTable, EvidenceRef, Facts, HelpTip, Inspector, InspectorSection, Panel, Timestamp, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Reading } from "../timeline/states";
import s from "../timeline/timeline.module.css";

const POOL = /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$/;

type Member = { id: string; name: string | null };

export default function PoolView() {
  const caseId = useWorkspace().caseData.case_id;
  const [state, setState] = useState<CorrelationPoolState | null>(null);
  const [names, setNames] = useState<Map<string, string>>(new Map());
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    Promise.all([correlationApi.pool(caseId), api.listCases().catch(() => [])])
      .then(([p, cases]) => {
        if (!live) return;
        setState(p);
        setDraft(p.pool ?? "");
        setNames(new Map(cases.map((k) => [k.case_id, k.name])));
      })
      .catch((err) => live && setError(errorText(err, "The correlation pool could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId]);

  const act = async (f: () => Promise<CorrelationPoolState | null>) => {
    setBusy(true);
    setError("");
    try {
      const next = await f();
      setState(next ?? { case_id: caseId, pool: null, joined_at: null, member_case_ids: [] });
      if (!next) setDraft("");
    } catch (err) {
      setError(errorText(err, "The setting could not be saved."));
    } finally {
      setBusy(false);
    }
  };
  const name = draft.trim();
  const valid = POOL.test(name);
  const members: Member[] = (state?.member_case_ids ?? []).map((id) => ({ id, name: names.get(id) ?? null }));
  const sel = members.find((m) => m.id === open) ?? null;
  const cols: Column<Member>[] = [
    { id: "name", header: "Other case in this pool", cell: (m) => <a className={u.link} href={`/case/${m.id}`}>{m.name ?? "Case"}</a>, sortValue: (m) => m.name },
    { id: "id", header: "Case id", cell: (m) => <span className={s.mono}>{m.id.slice(0, 8)}</span>, width: "120px" },
  ];

  return (
    <div className={s.view}>
      <Panel
        title="Correlation pool"
        titleId="pool-h"
        data-testid="correlation-pool"
        flush
        meta={state && (state.pool ? `In pool ${state.pool}` : "Not in a pool")}
        help={
          <HelpTip title="Correlation pool">
            Other cases can only be searched from this one, and this one from them, when both join the same named pool. Only file hashes, account ids and email
            addresses are compared, never message text. Every search is recorded in both cases.
          </HelpTip>
        }
      >
        {!state && !error && <Reading />}
        {error && (
          <AvailabilityState kind="error" title="The pool setting could not be read or saved." role="alert" inline>
            {error}
          </AvailabilityState>
        )}
        {state && (
          <>
            {state.pool && (
              <div className={s.pad}>
                <Facts items={[["Pool", state.pool], ["Joined", <Timestamp key="j" value={state.joined_at} />]]} />
              </div>
            )}
            <form
              className={s.form}
              onSubmit={(x) => {
                x.preventDefault();
                if (valid && name !== state.pool) void act(() => correlationApi.join(caseId, name));
              }}
            >
              <label className={u.field}>
                Pool name
                <input className={u.input} value={draft} maxLength={60} onChange={(x) => setDraft(x.target.value)} disabled={busy} />
              </label>
              <Button type="submit" variant="primary" small disabled={busy || !valid || name === state.pool}>
                {state.pool ? "Move to this pool" : "Join pool"}
              </Button>
              {state.pool && (
                <Button
                  small
                  disabled={busy}
                  onClick={() =>
                    void act(async () => {
                      await correlationApi.leave(caseId);
                      return null;
                    })
                  }
                >
                  Leave pool
                </Button>
              )}
              {draft && !valid && <span className={s.warnText}>Letters, digits, spaces, dots, underscores or hyphens; up to 60 characters.</span>}
            </form>
          </>
        )}
      </Panel>
      {state?.pool && (
        <Panel title="Other cases in this pool" titleId="pool-members-h" flush meta={`${members.length}`}>
          <DataTable
            caption="Other cases in this pool"
            hideCaption
            columns={cols}
            rows={members}
            rowKey={(m) => m.id}
            activeKey={open}
            onActiveChange={(k) => setOpen(k)}
            empty="No other case has joined this pool yet."
          />
        </Panel>
      )}
      {sel && (
        <Inspector title={sel.name ?? "Case"} subtitle="Other case in this pool" onClose={() => setOpen(null)}>
          <InspectorSection title="Case">
            <EvidenceRef value={sel.id} />
            <div className={s.actions}>
              <ButtonLink small href={`/case/${sel.id}`} icon="external">
                Open case
              </ButtonLink>
            </div>
          </InspectorSection>
        </Inspector>
      )}
    </div>
  );
}
