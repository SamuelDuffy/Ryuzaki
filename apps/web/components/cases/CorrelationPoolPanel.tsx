"use client";

// XCASE: the case's correlation pool setting (Overview). Cross-case lookups are off until the
// case joins a named pool; "Seen in other cases" in the artifact detail then searches only the
// other cases that joined the same pool. Joining, switching and leaving are audited.
import { useEffect, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import { correlationApi, type CorrelationPoolState } from "@/lib/api/correlation";
import a from "./artifacts.module.css";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";

const POOL = /^[A-Za-z0-9][A-Za-z0-9 ._-]{0,59}$/;

export function CorrelationPoolPanel({ caseId }: { caseId: string }) {
  const [state, setState] = useState<CorrelationPoolState | null>(null);
  const [names, setNames] = useState<Map<string, string>>(new Map());
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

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
  const others = state?.member_case_ids ?? [];

  return (
    <section className={v.panel} aria-labelledby="pool-h" data-testid="correlation-pool">
      <div className={v.panelHead}>
        <h2 id="pool-h">Correlation pool</h2>
        <span className={v.panelNote}>{state?.pool ? `In pool ${state.pool}` : "Not in a pool"}</span>
      </div>
      <p className={v.panelNote}>
        Other cases can only be searched from this one, and this one from them, when both join the same named pool. Only file hashes, account ids and
        email addresses are compared, never message text. Every search is recorded in both cases.
      </p>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      <form
        className={m.inline}
        style={{ alignItems: "end", flexWrap: "wrap" }}
        onSubmit={(x) => {
          x.preventDefault();
          if (valid && name !== state?.pool) void act(() => correlationApi.join(caseId, name));
        }}
      >
        <label className={m.field}>
          Pool name
          <input value={draft} maxLength={60} onChange={(x) => setDraft(x.target.value)} disabled={busy || !state} />
        </label>
        <button type="submit" className={e.action} disabled={busy || !state || !valid || name === state.pool}>
          {state?.pool ? "Move to this pool" : "Join pool"}
        </button>
        {state?.pool && (
          <button
            type="button"
            className={e.clear}
            disabled={busy}
            onClick={() =>
              void act(async () => {
                await correlationApi.leave(caseId);
                return null;
              })
            }
          >
            Leave pool
          </button>
        )}
      </form>
      {draft && !valid && <p className={m.small}>Letters, digits, spaces, dots, underscores or hyphens; up to 60 characters.</p>}
      {state?.pool && (
        <table className={m.table} aria-label="Other cases in this pool">
          <thead>
            <tr>
              <th scope="col">Other case in this pool</th>
              <th scope="col">Case id</th>
            </tr>
          </thead>
          <tbody>
            {others.map((id) => (
              <tr key={id}>
                <td>
                  <a href={`/case/${id}`}>{names.get(id) ?? "Case"}</a>
                </td>
                <td className={a.mono}>{id.slice(0, 8)}</td>
              </tr>
            ))}
            {!others.length && (
              <tr>
                <td colSpan={2} className={m.small}>
                  No other case has joined this pool yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
    </section>
  );
}
