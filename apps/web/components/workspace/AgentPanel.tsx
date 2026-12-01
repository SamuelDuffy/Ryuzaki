"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError, errorText, type ApiClient } from "@/lib/api/client";
import type { PlanResponse } from "@/lib/api/types";
import {
  checkPair,
  type CaseFile,
  type SideRef,
  type WsRules,
} from "@/lib/demo/caseWorkspace";
import type { AliasLink } from "@/lib/aliases";
import { reviewRequest } from "@/lib/review";
import { REVIEW_NONE, REVIEW_RUNNING, REVIEW_UNAVAILABLE, ReviewItems, reviewStatusText, usePlanReview } from "./ReviewWarnings";
import p from "./AgentPanel.module.css";
import s from "./workspace.module.css";

/**
 * Agent panel: the examiner types a request, the local assistant (POST /v1/plan) PROPOSES the
 * questioned and known accounts, and the examiner approves, edits or rejects. Approving only
 * fills the question bar; nothing runs until the examiner presses Compare.
 * Only structure is sent: the request and the case's file and account names, never message text.
 */

/** The /v1/plan `files` map: file name to account names, plus the exhibit id for each name. */
export function planFiles(files: CaseFile[]): {
  map: Record<string, string[]>;
  idByKey: Map<string, string>;
} {
  const withAccounts = files.filter(
    (f) => f.accounts.length + (f.smallAccounts?.length ?? 0) > 0,
  );
  const count = new Map<string, number>();
  for (const f of withAccounts) count.set(f.name, (count.get(f.name) ?? 0) + 1);
  const map: Record<string, string[]> = {};
  const idByKey = new Map<string, string>();
  for (const f of withAccounts) {
    // Two exhibits with the same file name stay distinct for the assistant.
    const key = (count.get(f.name) ?? 0) > 1 ? `${f.name} (${f.id})` : f.name;
    map[key] = [...f.accounts, ...(f.smallAccounts ?? [])].map((a) => a.name);
    idByKey.set(key, f.id);
  }
  return { map, idByKey };
}

export interface PlacedSide {
  name: string;
  ref: SideRef | null;
  /** Why the account can't be placed on this side, in plain words. */
  problem?: string;
}

/** Find a proposed account in the files the plan reads (the one with most messages wins). */
export function placeSide(
  name: string,
  planFileKeys: string[],
  idByKey: Map<string, string>,
  files: CaseFile[],
): PlacedSide {
  const ids = new Set(
    (planFileKeys.length ? planFileKeys : [...idByKey.keys()])
      .map((k) => idByKey.get(k))
      .filter((x): x is string => !!x),
  );
  const pool = files.filter((f) => ids.has(f.id));
  let best: { fileId: string; messages: number } | null = null;
  for (const f of pool) {
    const a = f.accounts.find((x) => x.name === name);
    if (a && (!best || a.messages > best.messages)) best = { fileId: f.id, messages: a.messages };
  }
  if (best) return { name, ref: { fileId: best.fileId, account: name } };
  const small = pool.find((f) => f.smallAccounts?.some((x) => x.name === name));
  if (small)
    return {
      name,
      ref: null,
      problem: `${name} has too few messages in ${small.id} (${small.name}) to be used.`,
    };
  return { name, ref: null, problem: `${name} isn’t in the files the plan reads.` };
}

const REFUSALS: Record<string, string> = {
  population_search:
    "Ryuzaki doesn’t search a case for who wrote something, rank accounts or look for other accounts. It only checks whether two accounts you choose write in a way consistent with one author. Name the two accounts you want compared.",
  out_of_scope:
    "That is outside what Ryuzaki does. It only checks whether two accounts you choose write in a way consistent with one author.",
};

type View =
  | { kind: "idle" }
  | { kind: "off"; text: string }
  | { kind: "unreachable"; text: string }
  | { kind: "error"; text: string }
  | { kind: "refused"; text: string }
  | { kind: "clarify"; text: string }
  | { kind: "info"; text: string }
  | { kind: "approved"; text: string }
  | {
      kind: "proposal";
      known: PlacedSide;
      questioned: PlacedSide;
      fileNames: string[];
      note: string;
    };

const str = (x: unknown): string | null => (typeof x === "string" ? x : null);
const strs = (x: unknown): string[] =>
  Array.isArray(x) ? x.filter((v): v is string => typeof v === "string") : [];

const optionKey = (r: SideRef) => `${r.fileId}\u0000${r.account}`;
function fromKey(k: string): SideRef | null {
  const i = k.indexOf("\u0000");
  return i < 0 ? null : { fileId: k.slice(0, i), account: k.slice(i + 1) };
}

function CheckList({ known, questioned, files, rules }: {
  known: SideRef | null;
  questioned: SideRef | null;
  files: CaseFile[];
  rules: WsRules;
}) {
  const checks = checkPair(known, questioned, files, rules);
  return (
    <ul className={s.checks}>
      {checks.map((c) => (
        <li key={c.text} className={c.tone === "todo" ? `${s.check} ${s.checkMuted}` : s.check}>
          <span className={s[`dot_${c.tone}`]} aria-hidden="true" />
          <span>
            <span className={s.srOnly}>
              {c.tone === "ok" ? "Passes: " : c.tone === "problem" ? "Problem: " : "To do: "}
            </span>
            {c.text}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function AgentPanel({
  files,
  rules,
  client,
  caseId,
  links = [],
  onApprove,
}: {
  files: CaseFile[];
  rules: WsRules;
  client: ApiClient;
  /** Saved case to record proposals against (audit trail, hashes only). */
  caseId?: string;
  /** The examiner's alias links, for the reviewer (A7). */
  links?: AliasLink[];
  /** Fill the question bar with the approved sides. Must not run a comparison. */
  onApprove: (known: SideRef, questioned: SideRef) => void;
}) {
  const [request, setRequest] = useState("");
  const [asking, setAsking] = useState(false);
  const [view, setView] = useState<View>({ kind: "idle" });
  const [editing, setEditing] = useState(false);
  const [draftK, setDraftK] = useState("");
  const [draftQ, setDraftQ] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const resultHeading = useRef<HTMLHeadingElement>(null);
  const firstSelect = useRef<HTMLSelectElement>(null);

  const [shown, setShown] = useState(0);
  const show = (v: View) => {
    setView(v);
    setEditing(false);
    setShown((n) => n + 1);
  };
  // After each new result, move focus to it so keyboard and screen-reader users land on it.
  useEffect(() => {
    if (shown) resultHeading.current?.focus();
  }, [shown]);

  const { map } = planFiles(files);
  const canAsk = request.trim().length > 0 && Object.keys(map).length > 0 && !asking;

  const ask = async (e: FormEvent) => {
    e.preventDefault();
    if (!canAsk) return;
    const { map: fileMap, idByKey } = planFiles(files);
    setAsking(true);
    let res: PlanResponse;
    try {
      res = await client.plan({ request: request.trim(), files: fileMap, ...(caseId ? { case_id: caseId } : {}) });
    } catch (err) {
      setAsking(false);
      if (err instanceof ApiError && (err.code === "agent_unavailable" || err.status === 503))
        return show({
          kind: "off",
          text: "The local assistant is off, so nothing was proposed. Choose the accounts yourself below, or start the assistant on this computer and ask again.",
        });
      if (err instanceof ApiError && err.status === 0)
        return show({
          kind: "unreachable",
          text: "The Ryuzaki service could not be reached, so the assistant can’t be asked. Choose the accounts yourself below.",
        });
      return show({ kind: "error", text: errorText(err, "The assistant could not answer.") });
    }
    setAsking(false);
    const args = res.proposed_args ?? {};
    switch (res.proposed_tool) {
      case "compare_accounts": {
        const keys = strs(args.files);
        const a = str(args.account_a);
        const b = str(args.account_b);
        if (!a || !b) return show({ kind: "error", text: "The assistant’s proposal was incomplete. Try rephrasing." });
        // account_a is the known reference, account_b the questioned account (agent_tools.py).
        const known = placeSide(a, keys, idByKey, files);
        const questioned = placeSide(b, keys, idByKey, files);
        return show({ kind: "proposal", known, questioned, fileNames: keys, note: res.note });
      }
      case "refuse":
        return show({
          kind: "refused",
          text: REFUSALS[str(args.reason) ?? ""] ?? REFUSALS.out_of_scope,
        });
      case "ask_clarification":
        return show({ kind: "clarify", text: str(args.question) ?? "Could you rephrase the request?" });
      case "list_accounts":
        return show({
          kind: "info",
          text: `The accounts in ${strs(args.files).join(", ") || "the case"} are listed under each file below. Choose one to be questioned and one to be known, or ask again naming two accounts.`,
        });
      case "propose_alias_merge":
        return show({
          kind: "info",
          text: `The assistant suggests ${strs(args.accounts).join(" and ")} may be one person. Merging account names isn’t available in the workspace yet, so nothing was changed.`,
        });
      default:
        return show({ kind: "error", text: "The assistant proposed something the workspace can’t use. Try rephrasing." });
    }
  };

  const options = files.flatMap((f) =>
    rules.byRegister[f.register]
      ? f.accounts.map((a) => ({
          key: optionKey({ fileId: f.id, account: a.name }),
          label: `${a.name}, in ${f.id} ${f.name} (${a.messages.toLocaleString("en-GB")} messages)`,
        }))
      : [],
  );

  const proposal = view.kind === "proposal" ? view : null;
  const knownRef = proposal ? (editing ? fromKey(draftK) : proposal.known.ref) : null;
  const questionedRef = proposal ? (editing ? fromKey(draftQ) : proposal.questioned.ref) : null;
  const canApprove =
    !!knownRef && !!questionedRef && optionKey(knownRef) !== optionKey(questionedRef);
  // Skeptical reviewer (A7): warnings only. The assistant may reorder and reword them only for
  // the proposal as made, not on every edit.
  const reviewed = usePlanReview(
    proposal
      ? reviewRequest(knownRef, questionedRef, files, rules, links, {
          source: "proposal",
          phrase: !editing,
          caseId,
        })
      : null,
    client,
  );
  const review = reviewed.review;

  const startEdit = () => {
    if (!proposal) return;
    setDraftK(proposal.known.ref ? optionKey(proposal.known.ref) : "");
    setDraftQ(proposal.questioned.ref ? optionKey(proposal.questioned.ref) : "");
    setEditing(true);
  };
  useEffect(() => {
    if (editing) firstSelect.current?.focus();
  }, [editing]);

  const approve = () => {
    if (!knownRef || !questionedRef || !canApprove) return;
    onApprove(knownRef, questionedRef);
    show({
      kind: "approved",
      text: `Approved: ${questionedRef.account} as questioned writing and ${knownRef.account} as known writing. The question above now uses them. Nothing has been compared; press Compare when you’re ready.`,
    });
  };

  const reject = () => {
    setView({ kind: "idle" });
    setEditing(false);
    setRequest("");
    input.current?.focus();
  };

  const sideText = (side: PlacedSide, ref: SideRef | null) => {
    const f = ref && files.find((x) => x.id === ref.fileId);
    const a = f?.accounts.find((x) => x.name === ref?.account);
    if (!ref || !f || !a) return { name: side.name, where: side.problem ?? "Not found" };
    return {
      name: ref.account,
      where: `in ${f.id}, ${f.name}, ${a.messages.toLocaleString("en-GB")} messages`,
    };
  };

  const titles: Record<View["kind"], string> = {
    idle: "",
    off: "The local assistant is off",
    unreachable: "The Ryuzaki service isn’t running",
    error: "No proposal",
    refused: "Request refused",
    clarify: "The assistant needs more detail",
    info: "Nothing to approve",
    approved: "Plan approved",
    proposal: "Proposed plan: check it before approving",
  };

  return (
    <section aria-labelledby="agent-title" className={p.panel}>
      <div className={p.head}>
        <h2 id="agent-title" className={s.questionLabel}>
          Ask the assistant
        </h2>
        <span className={s.rulesSource}>
          Runs on this computer. It sees file and account names, never messages.
        </span>
      </div>
      <form className={p.form} onSubmit={ask}>
        <label htmlFor="agent-request" className={p.label}>
          Describe the question in your own words
        </label>
        <div className={p.row}>
          <input
            id="agent-request"
            ref={input}
            className={p.input}
            type="text"
            maxLength={2000}
            autoComplete="off"
            placeholder="For example: is the throwaway account the same writer as the account we know?"
            value={request}
            onChange={(e) => setRequest(e.target.value)}
          />
          <button type="submit" className={s.secondary} disabled={!canAsk}>
            {asking ? "Asking…" : "Propose"}
          </button>
        </div>
        <p className={p.hint}>
          The assistant only proposes. You approve, edit or reject, and nothing is compared until
          you press Compare.
        </p>
      </form>

      {view.kind !== "idle" && (
        <div
          className={
            view.kind === "refused" || view.kind === "error"
              ? `${p.result} ${s.problem}`
              : view.kind === "proposal"
                ? `${p.result} ${p.proposal}`
                : `${p.result} ${p.plain}`
          }
          data-testid="agent-result"
        >
          <h3 ref={resultHeading} tabIndex={-1} className={p.resultTitle}>
            {titles[view.kind]}
          </h3>
          {view.kind !== "proposal" && <p className={p.resultText}>{view.text}</p>}

          {proposal && (
            <>
              {!editing ? (
                <p className={p.sides}>
                  {(
                    [
                      ["Questioned writing", proposal.questioned, proposal.questioned.ref],
                      ["Known writing", proposal.known, proposal.known.ref],
                    ] as const
                  ).map(([role, side, ref]) => {
                    const t = sideText(side, ref);
                    return (
                      <span key={role} className={s.slot}>
                        <span className={s.slotRole}>{role}</span>
                        <span className={s.slotName}>{t.name}</span>
                        <span className={s.slotWhere}>{t.where}</span>
                      </span>
                    );
                  })}
                </p>
              ) : (
                <div className={p.edit}>
                  <label className={p.label} htmlFor="agent-edit-q">
                    Questioned writing
                  </label>
                  <select
                    id="agent-edit-q"
                    ref={firstSelect}
                    className={p.select}
                    value={draftQ}
                    onChange={(e) => setDraftQ(e.target.value)}
                  >
                    <option value="">Not chosen</option>
                    {options.map((o) => (
                      <option key={o.key} value={o.key}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  <label className={p.label} htmlFor="agent-edit-k">
                    Known writing
                  </label>
                  <select
                    id="agent-edit-k"
                    className={p.select}
                    value={draftK}
                    onChange={(e) => setDraftK(e.target.value)}
                  >
                    <option value="">Not chosen</option>
                    {options.map((o) => (
                      <option key={o.key} value={o.key}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                </div>
              )}
              <p className={p.resultText}>
                Files the plan reads:{" "}
                {proposal.fileNames.length ? proposal.fileNames.join(", ") : "all files in the case"}.{" "}
                {proposal.note}
              </p>
              <h4 className={p.checksTitle}>Checks before approving</h4>
              <CheckList known={knownRef} questioned={questionedRef} files={files} rules={rules} />
              <p className={s.srOnly} role="status">
                {reviewStatusText(reviewed)}
              </p>
              {reviewed.state !== "off" && (
                <>
                  <h4 className={p.checksTitle}>Automatic checks (they don’t block anything)</h4>
                  {reviewed.state === "running" && <p className={p.hint}>{REVIEW_RUNNING}</p>}
                  {reviewed.state === "unavailable" && (
                    <p className={p.hint} data-testid="review-unavailable">
                      {REVIEW_UNAVAILABLE}
                    </p>
                  )}
                  {review &&
                    (review.warnings.length ? (
                      <ul className={s.checks} data-testid="review-warnings">
                        <ReviewItems review={review} />
                      </ul>
                    ) : (
                      <p className={p.hint}>{REVIEW_NONE}</p>
                    ))}
                  {review?.phrasing === "assistant" && (
                    <p className={p.hint}>
                      Ordered and reworded by the local assistant. The warnings themselves come from fixed checks.
                    </p>
                  )}
                </>
              )}
              {knownRef && questionedRef && !canApprove && (
                <p className={p.resultText}>Choose two different accounts.</p>
              )}
              <div className={s.actionButtons + " " + p.buttons}>
                <button type="button" className={s.secondary} onClick={reject}>
                  Reject
                </button>
                {editing ? (
                  <button type="button" className={s.secondary} onClick={() => setEditing(false)}>
                    Undo edits
                  </button>
                ) : (
                  <button type="button" className={s.secondary} onClick={startEdit}>
                    Edit
                  </button>
                )}
                <button
                  type="button"
                  className={s.primary}
                  disabled={!canApprove}
                  onClick={approve}
                >
                  {editing ? "Approve edited plan" : "Approve"}
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </section>
  );
}
