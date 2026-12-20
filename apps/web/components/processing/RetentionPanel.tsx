"use client";

// The case's retention policy: its current revision, what it does to export and sharing now (the
// API enforces it on those routes and records every refusal and warning), and a form to declare
// a new revision. Earlier revisions are kept and listed.
import { useState } from "react";
import { errorText } from "@/lib/api/client";
import { BASIS_LABEL, ROLE_LABEL, RULE_LABEL, labApi, type PolicyRule, type RetentionBasis, type RetentionOut } from "@/lib/api/lab";
import { Button, DataTable, Facts, HelpTip, Panel, Timestamp, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import g from "@/components/global/global.module.css";

const OUTCOME: Record<RetentionOut["export_outcome"], { text: string; tone?: string }> = {
  allowed: { text: "Allowed", tone: "ok" },
  ack_required: { text: "Warns: goes ahead once acknowledged", tone: "warn" },
  acknowledged: { text: "Acknowledged", tone: "warn" },
  refused: { text: "Refused", tone: "danger" },
};
const WHY: Record<RetentionOut["export_rule_code"], string> = {
  no_policy: "No policy declared",
  policy_allows: "The policy allows it",
  policy_warns: "The policy warns",
  policy_refuses: "The policy refuses it",
  retention_period_ended: "The retention period has ended",
};

type NowRow = { action: "export" | "share"; label: string; rule: PolicyRule | null; outcome: RetentionOut["export_outcome"]; why: RetentionOut["export_rule_code"] };
type Revision = NonNullable<RetentionOut["revisions"]>[number];

export function RetentionPanel({ caseId, retention, onSaved, zone }: { caseId: string; retention: RetentionOut; onSaved: () => void; zone: string }) {
  const cur = retention.current;
  const [editing, setEditing] = useState(false);
  const [basis, setBasis] = useState<RetentionBasis>(cur?.basis ?? "agency_policy");
  const [reference, setReference] = useState(cur?.reference ?? "");
  const [until, setUntil] = useState(cur?.retain_until ?? "");
  const [exportRule, setExportRule] = useState<PolicyRule>(cur?.export_rule ?? "allow");
  const [shareRule, setShareRule] = useState<PolicyRule>(cur?.share_rule ?? "allow");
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

  const now: NowRow[] = [
    { action: "export", label: "Export (case export, redacted copy)", rule: cur?.export_rule ?? null, outcome: retention.export_outcome, why: retention.export_rule_code },
    { action: "share", label: "Sharing (exhibit package)", rule: cur?.share_rule ?? null, outcome: retention.share_outcome, why: retention.share_rule_code },
  ];
  const ncols: Column<NowRow>[] = [
    { id: "a", header: "Action", cell: (r) => r.label },
    { id: "rule", header: "Declared rule", cell: (r) => (r.rule ? RULE_LABEL[r.rule] : <span className={g.muted}>None</span>), width: "26%" },
    {
      id: "now",
      header: "Now",
      cell: (r) => (
        <span className={g.state} data-tone={OUTCOME[r.outcome].tone} title={WHY[r.why]} style={{ whiteSpace: "normal" }}>
          {OUTCOME[r.outcome].text}
        </span>
      ),
      width: "30%",
    },
  ];
  const rcols: Column<Revision>[] = [
    { id: "rev", header: "Revision", cell: (p) => p.revision, sortValue: (p) => p.revision, align: "end", width: "80px" },
    { id: "when", header: "Declared", cell: (p) => <Timestamp value={p.declared_at} zone={zone} /> },
    { id: "by", header: "By", cell: (p) => ROLE_LABEL[p.declared_by_role], width: "100px" },
    { id: "ex", header: "Export", cell: (p) => RULE_LABEL[p.export_rule].split(",")[0], width: "70px" },
    { id: "sh", header: "Sharing", cell: (p) => RULE_LABEL[p.share_rule].split(",")[0], width: "70px" },
  ];

  return (
    <Panel
      title="Retention policy"
      titleId="ret-h"
      help={
        <HelpTip title="Retention policy" align="end">
          A declared policy is enforced by the service on case export, redacted-copy export and exhibit packages. A refusal, a warning that needs acknowledgement and an acknowledged warning are each
          recorded in the case history before anything is built. Earlier revisions are kept.
        </HelpTip>
      }
      actions={
        !editing ? (
          <Button small onClick={() => setEditing(true)}>
            {cur ? "Declare a new revision" : "Declare a policy"}
          </Button>
        ) : undefined
      }
      flush
    >
      <div style={{ padding: "12px 16px" }}>
        {cur ? (
          <Facts
            items={[
              ["Revision", `${cur.revision}, declared by the ${ROLE_LABEL[cur.declared_by_role]}`],
              ["Declared", <Timestamp key="d" value={cur.declared_at} zone={zone} />],
              ["Basis", `${BASIS_LABEL[cur.basis]}: ${cur.reference}`],
              ["Retain until", cur.retain_until ?? <span key="r" className={g.muted}>Not declared</span>],
              [
                "Case deleted after",
                <span key="c">
                  <Timestamp value={retention.case_delete_after} zone={zone} style="date" />
                  {retention.deletion_before_retention_end && (
                    <span className={g.state} data-tone="danger">
                      {" "}
                      before the retention period ends
                    </span>
                  )}
                </span>,
              ],
            ]}
          />
        ) : (
          <p className={g.note} style={{ margin: 0 }}>
            No policy declared for this case: export and sharing are allowed. Case deleted after <Timestamp value={retention.case_delete_after} zone={zone} style="date" />.
          </p>
        )}
      </div>
      <DataTable caption="What the retention policy does now" hideCaption columns={ncols} rows={now} rowKey={(r) => r.action} rowAttrs={(r) => ({ "data-action": r.action })} />
      {editing && (
        <form
          className={g.form}
          style={{ borderTop: "1px solid var(--line)" }}
          aria-label="Declare retention policy"
          onSubmit={(e) => {
            e.preventDefault();
            if (reference.trim()) void save();
          }}
        >
          <label className={u.field}>
            Basis
            <select className={u.input} value={basis} onChange={(e) => setBasis(e.target.value as RetentionBasis)}>
              {(Object.keys(BASIS_LABEL) as RetentionBasis[]).map((b) => (
                <option key={b} value={b}>
                  {BASIS_LABEL[b]}
                </option>
              ))}
            </select>
          </label>
          <label className={u.field}>
            Reference
            <input className={u.input} value={reference} maxLength={200} onChange={(e) => setReference(e.target.value)} placeholder="Policy section or order number" />
          </label>
          <label className={u.field}>
            Retain until
            <input className={u.input} type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
          </label>
          <label className={u.field}>
            Export
            <select className={u.input} value={exportRule} onChange={(e) => setExportRule(e.target.value as PolicyRule)}>
              {rules}
            </select>
          </label>
          <label className={u.field}>
            Sharing
            <select className={u.input} value={shareRule} onChange={(e) => setShareRule(e.target.value as PolicyRule)}>
              {rules}
            </select>
          </label>
          <label className={u.field}>
            Declared by
            <select className={u.input} value={role} onChange={(e) => setRole(e.target.value as "lab_manager" | "custodian")}>
              <option value="lab_manager">Lab manager</option>
              <option value="custodian">Custodian</option>
            </select>
          </label>
          {error && (
            <p className={g.formError} role="alert">
              {error}
            </p>
          )}
          <div className={g.formActions}>
            <Button type="submit" variant="primary" small disabled={!reference.trim()}>
              Save policy
            </Button>
            <Button small onClick={() => setEditing(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
      {(retention.revisions ?? []).length > 1 && (
        <div style={{ borderTop: "1px solid var(--line)" }}>
          <DataTable caption="Retention policy revisions" columns={rcols} rows={[...(retention.revisions ?? [])].reverse()} rowKey={(p) => String(p.revision)} />
        </div>
      )}
    </Panel>
  );
}
