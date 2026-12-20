"use client";

// The case's retention policy: its current revision, what it does to export and sharing now (the
// API enforces it on those routes and records every refusal and warning), and a form to declare
// a new revision. Earlier revisions are kept and listed.
import { useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  BASIS_LABEL,
  ROLE_LABEL,
  RULE_LABEL,
  labApi,
  type PolicyRule,
  type RetentionBasis,
  type RetentionOut,
} from "@/lib/api/lab";
import l from "./lab.module.css";
import { time } from "./labText";

const OUTCOME: Record<RetentionOut["export_outcome"], string> = {
  allowed: "Allowed",
  ack_required: "Warns: goes ahead once acknowledged",
  acknowledged: "Acknowledged",
  refused: "Refused",
};
const WHY: Record<RetentionOut["export_rule_code"], string> = {
  no_policy: "No policy declared",
  policy_allows: "The policy allows it",
  policy_warns: "The policy warns",
  policy_refuses: "The policy refuses it",
  retention_period_ended: "The retention period has ended",
};

export function RetentionPanel({
  caseId,
  retention,
  onSaved,
}: {
  caseId: string;
  retention: RetentionOut;
  onSaved: () => void;
}) {
  const cur = retention.current;
  const [editing, setEditing] = useState(false);
  const [basis, setBasis] = useState<RetentionBasis>(
    cur?.basis ?? "agency_policy",
  );
  const [reference, setReference] = useState(cur?.reference ?? "");
  const [until, setUntil] = useState(cur?.retain_until ?? "");
  const [exportRule, setExportRule] = useState<PolicyRule>(
    cur?.export_rule ?? "allow",
  );
  const [shareRule, setShareRule] = useState<PolicyRule>(
    cur?.share_rule ?? "allow",
  );
  const [role, setRole] = useState<"lab_manager" | "custodian">("lab_manager");
  const [error, setError] = useState("");

  const save = async () => {
    setError("");
    try {
      await labApi.declareRetention(caseId, {
        base_revision: cur?.revision ?? null,
        basis,
        reference: reference.trim(),
        retain_until: until || null,
        export_rule: exportRule,
        share_rule: shareRule,
        declared_by_role: role,
      });
      setEditing(false);
      onSaved();
    } catch (e) {
      setError(errorText(e, "The policy could not be saved."));
    }
  };

  const rules = (Object.keys(RULE_LABEL) as PolicyRule[]).map((r) => (
    <option key={r} value={r}>
      {RULE_LABEL[r]}
    </option>
  ));

  return (
    <section className={l.panel} aria-labelledby="ret-h">
      <div className={l.panelHead}>
        <h2 id="ret-h">Retention policy</h2>
        <span className={l.note}>
          {cur
            ? `Revision ${cur.revision}, declared by the ${ROLE_LABEL[cur.declared_by_role]} on ${time(cur.declared_at)}`
            : "No policy declared for this case"}
        </span>
        <span className={l.spacer} />
        {!editing && (
          <button
            type="button"
            className={l.ghost}
            onClick={() => setEditing(true)}
          >
            {cur ? "Declare a new revision" : "Declare a policy"}
          </button>
        )}
      </div>
      {cur && (
        <dl className={l.facts}>
          <dt>Basis</dt>
          <dd>{BASIS_LABEL[cur.basis]}</dd>
          <dt>Reference</dt>
          <dd>{cur.reference}</dd>
          <dt>Retain until</dt>
          <dd>
            {cur.retain_until ?? <span className={l.muted}>Not declared</span>}
          </dd>
          <dt>Case deleted</dt>
          <dd>
            {retention.case_delete_after.slice(0, 10)}
            {retention.deletion_before_retention_end && (
              <span className={l.overdue}>
                {" "}
                before the retention period ends
              </span>
            )}
          </dd>
        </dl>
      )}
      <div className={l.wrap}>
        <table
          className={l.table}
          aria-label="What the retention policy does now"
        >
          <thead>
            <tr>
              <th scope="col">Action</th>
              <th scope="col">Declared rule</th>
              <th scope="col">Now</th>
              <th scope="col">Why</th>
            </tr>
          </thead>
          <tbody>
            <tr data-action="export">
              <th scope="row">Export (case export, redacted copy)</th>
              <td>
                {cur ? (
                  RULE_LABEL[cur.export_rule]
                ) : (
                  <span className={l.muted}>None</span>
                )}
              </td>
              <td>{OUTCOME[retention.export_outcome]}</td>
              <td>{WHY[retention.export_rule_code]}</td>
            </tr>
            <tr data-action="share">
              <th scope="row">Sharing (exhibit package)</th>
              <td>
                {cur ? (
                  RULE_LABEL[cur.share_rule]
                ) : (
                  <span className={l.muted}>None</span>
                )}
              </td>
              <td>{OUTCOME[retention.share_outcome]}</td>
              <td>{WHY[retention.share_rule_code]}</td>
            </tr>
          </tbody>
        </table>
      </div>
      {editing && (
        <form
          className={l.form}
          aria-label="Declare retention policy"
          onSubmit={(e) => {
            e.preventDefault();
            if (reference.trim()) void save();
          }}
        >
          <label>
            <span>Basis</span>
            <select
              value={basis}
              onChange={(e) => setBasis(e.target.value as RetentionBasis)}
            >
              {(Object.keys(BASIS_LABEL) as RetentionBasis[]).map((b) => (
                <option key={b} value={b}>
                  {BASIS_LABEL[b]}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span>Reference</span>
            <input
              value={reference}
              maxLength={200}
              onChange={(e) => setReference(e.target.value)}
              placeholder="Policy section or order number"
            />
          </label>
          <label>
            <span>Retain until</span>
            <input
              type="date"
              value={until}
              onChange={(e) => setUntil(e.target.value)}
            />
          </label>
          <label>
            <span>Export</span>
            <select
              value={exportRule}
              onChange={(e) => setExportRule(e.target.value as PolicyRule)}
            >
              {rules}
            </select>
          </label>
          <label>
            <span>Sharing</span>
            <select
              value={shareRule}
              onChange={(e) => setShareRule(e.target.value as PolicyRule)}
            >
              {rules}
            </select>
          </label>
          <label>
            <span>Declared by</span>
            <select
              value={role}
              onChange={(e) =>
                setRole(e.target.value as "lab_manager" | "custodian")
              }
            >
              <option value="lab_manager">Lab manager</option>
              <option value="custodian">Custodian</option>
            </select>
          </label>
          {error && (
            <p className={`${l.err} ${l.wide}`} role="alert">
              {error}
            </p>
          )}
          <div className={l.formActions}>
            <button
              type="submit"
              className={l.primary}
              disabled={!reference.trim()}
            >
              Save policy
            </button>
            <button
              type="button"
              className={l.ghost}
              onClick={() => setEditing(false)}
            >
              Cancel
            </button>
          </div>
        </form>
      )}
      {(retention.revisions ?? []).length > 1 && (
        <div className={l.wrap}>
          <table className={l.table} aria-label="Retention policy revisions">
            <thead>
              <tr>
                <th scope="col">Revision</th>
                <th scope="col">Declared</th>
                <th scope="col">By</th>
                <th scope="col">Export</th>
                <th scope="col">Sharing</th>
                <th scope="col">Retain until</th>
              </tr>
            </thead>
            <tbody>
              {[...(retention.revisions ?? [])].reverse().map((p) => (
                <tr key={p.revision}>
                  <th scope="row">{p.revision}</th>
                  <td>{time(p.declared_at)}</td>
                  <td>{ROLE_LABEL[p.declared_by_role]}</td>
                  <td>{RULE_LABEL[p.export_rule]}</td>
                  <td>{RULE_LABEL[p.share_rule]}</td>
                  <td>
                    {p.retain_until ?? (
                      <span className={l.muted}>Not declared</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
