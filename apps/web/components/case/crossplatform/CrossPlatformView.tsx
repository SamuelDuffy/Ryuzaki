"use client";

// Analysis > Authorship > Cross-platform eligibility (Phase 10): EXPERIMENTAL, eligibility only.
// The examiner declares an ordered specification: KNOWN material (exhibit, account, platform,
// register), then QUESTIONED material. Known on A with questioned on B is a different
// specification from the reverse. The selected specification (URL key xs) shows its diagnostics,
// each with its reason code and the material it was read from. There is no cross-platform score,
// likelihood ratio or answer anywhere here. Below, the enrollment record for new-data collection:
// pseudonymous specimens with declared consent and independent linkage, ordered units, and
// usable units per direction and truth cell against the planning floor, as counts only.
import { useMemo, useState, type FormEvent } from "react";
import {
  crossPlatformApi,
  type CrossPlatformEligibility,
  type CrossPlatformOverview,
  type CrossPlatformSpec,
  type EligibilityDiagnostic,
  type EnrollmentRecord,
  type Platform,
  type WritingRegister,
} from "@/lib/api/crossPlatform";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  Button,
  DataTable,
  ExperimentalNotice,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  type Column,
} from "@/components/ui";
import { analysisModule, Control, LoadState, RunFacts, kit as k, type RunStatus } from "../analysis/kit";
import { Enrollment } from "./Enrollment";
import { CATEGORY, CODE, dirText, ELIGIBILITY, FORMAT_PLATFORM, PLATFORMS, PLATFORM_TEXT, problem, REGISTERS, REGISTER_TEXT, SIDE } from "./labels";
import x from "./crossPlatform.module.css";

type SideForm = { file: string; account: string; platform: Platform | ""; register: WritingRegister };
const EMPTY_SIDE: SideForm = { file: "", account: "", platform: "", register: "chat" };

export default function CrossPlatformView() {
  const def = analysisModule("cross-platform");
  const w = useWorkspace();
  const { caseData, loc, go, accounts, manifest } = w;
  const caseId = caseData.case_id;
  const xs = loc.params.xs ?? null;
  const [again, setAgain] = useState(0);
  const [state, retry] = useLoad<CrossPlatformOverview>(JSON.stringify([caseId, again]), () => crossPlatformApi.overview(caseId), "The cross-platform specifications could not be read.");
  const data = shown(state);
  const [record, setRecord] = useState<EnrollmentRecord | null>(null);
  const enrollment = record ?? data?.enrollment ?? null;
  const reload = () => {
    setRecord(null);
    setAgain((n) => n + 1);
  };

  const sources = useMemo(() => (manifest?.exhibits ?? []).filter((e) => e.artifact_kind === "message").map((e) => e.source), [manifest]);
  const accountLabel = (ref: string) => accounts?.list.find((a) => a.ref === ref)?.label ?? "an account";

  // ---- the ordered specification form
  const [known, setKnown] = useState<SideForm>(EMPTY_SIDE);
  const [questioned, setQuestioned] = useState<SideForm>(EMPTY_SIDE);
  const [formProblem, setFormProblem] = useState("");
  const [busy, setBusy] = useState(false);

  const declare = async (ev: FormEvent) => {
    ev.preventDefault();
    const sides = [known, questioned];
    if (sides.some((s) => !s.file || !s.account || !s.platform)) return setFormProblem("Choose the exhibit, account and platform of both sides.");
    const body = sides.map((s) => {
      const src = sources.find((x) => x.file_id === s.file);
      if (!src) return null;
      return {
        exhibit: { case_id: caseId, file_id: src.file_id, file_sha256: src.file_sha256, parse_revision: src.parse_revision, locator: { kind: "whole" as const } },
        account_ref: s.account,
        platform: s.platform as Platform,
        writing_register: s.register,
      };
    });
    if (!body[0] || !body[1]) return setFormProblem("An exhibit is no longer in the case.");
    setFormProblem("");
    setBusy(true);
    try {
      const spec = await crossPlatformApi.declare(caseId, { known: body[0], questioned: body[1] });
      reload();
      go({ merge: { xs: spec.spec_id } });
    } catch (e) {
      setFormProblem(problem(e));
    } finally {
      setBusy(false);
    }
  };

  const specs = data?.specs ?? [];
  const active = xs ? (specs.find((s) => s.spec_id === xs) ?? null) : null;
  const [eligState, eligRetry] = useLoad<CrossPlatformEligibility>(active ? JSON.stringify([caseId, active.spec_id, again]) : null, () => crossPlatformApi.eligibility(caseId, active?.spec_id ?? ""), "The eligibility diagnostics could not be read.");
  const elig = active ? shown(eligState) : null;
  const p = elig?.result.payload;

  if (!caseData.files.length)
    return (
      <div className={k.view} data-testid="cross-platform">
        <AvailabilityState kind="empty" title="No message exhibits yet. Add two, one from each platform." data-state="empty" />
      </div>
    );

  let status: RunStatus = { text: "Not run", tone: "muted", note: "Declare a specification, or select one." };
  if (active && eligState.kind === "loading") status = { text: "Checking…", tone: "muted" };
  else if (active && (eligState.kind === "error" || eligState.kind === "unavailable")) status = { text: "Failed", tone: "danger" };
  else if (p) status = { text: ELIGIBILITY[p.eligibility]?.text ?? p.eligibility, tone: ELIGIBILITY[p.eligibility]?.tone, note: ELIGIBILITY[p.eligibility]?.note };

  const sideText = (s: CrossPlatformSpec["known"]) => `${s.exhibit.file_id} · ${accountLabel(s.account_ref)}`;
  const specCols: Column<CrossPlatformSpec>[] = [
    { id: "k", header: "Known", cell: (s) => sideText(s.known), sortValue: (s) => sideText(s.known) },
    { id: "q", header: "Questioned", cell: (s) => sideText(s.questioned), sortValue: (s) => sideText(s.questioned) },
    { id: "d", header: "Direction", cell: (s) => dirText(s.direction.known_platform, s.direction.questioned_platform) },
    { id: "r", header: "Registers", cell: (s) => `${REGISTER_TEXT[s.known.writing_register]}, then ${REGISTER_TEXT[s.questioned.writing_register]}`, width: "150px" },
  ];
  const diagCols: Column<EligibilityDiagnostic>[] = [
    { id: "c", header: "Check", cell: (d) => CATEGORY[d.category] ?? d.category, width: "150px" },
    { id: "r", header: "Result", cell: (d) => <span className={k.tone} data-tone={d.passed ? "ok" : "danger"}>{d.passed ? "Passed" : "Failed"}</span>, sortValue: (d) => (d.passed ? 1 : 0), width: "80px" },
    { id: "code", header: "Reason", cell: (d) => <><span>{CODE[d.code] ?? d.code}</span> <code className={x.code}>{d.code}</code></> },
    { id: "s", header: "Side", cell: (d) => SIDE[d.side] ?? d.side, width: "90px" },
    { id: "src", header: "Read from", cell: (d) => d.sources.join(", ") || "–", width: "150px" },
    { id: "n", header: "Count", cell: (d) => (d.count == null ? "–" : d.count), align: "end", width: "70px" },
    { id: "t", header: "Detail", cell: (d) => d.detail },
  ];

  const withdraw = async (spec: CrossPlatformSpec) => {
    try {
      await crossPlatformApi.withdraw(caseId, spec.spec_id);
      go({ merge: { xs: "" } });
      reload();
    } catch (e) {
      setFormProblem(problem(e));
    }
  };

  const swap = () => {
    setKnown(questioned);
    setQuestioned(known);
  };

  return (
    <div className={k.view} data-testid="cross-platform">
      <ExperimentalNotice gate={def.status.gate ?? ""}>Eligibility diagnostics only. Nothing here compares the writing, and the production comparison is unchanged.</ExperimentalNotice>

      <Panel
        title="Ordered specification"
        titleId="xp-spec-h"
        help={
          <HelpTip title="Ordered specification">
            Known material first, then questioned material, each with the platform and register you declare. Known on A with questioned on B is a different question from the reverse, checked
            against its own direction and calibration. Any change is a new specification.
          </HelpTip>
        }
      >
        <form className={k.setup} onSubmit={declare} aria-labelledby="xp-spec-h">
          <div className={x.sides}>
            <SideFields legend="Known" value={known} onChange={setKnown} sources={sources} accounts={accounts?.list ?? []} />
            <SideFields legend="Questioned" value={questioned} onChange={setQuestioned} sources={sources} accounts={accounts?.list ?? []} />
          </div>
          <div className={k.runRow}>
            <Button type="submit" variant="primary" disabled={busy}>
              Declare specification
            </Button>
            <Button onClick={swap}>Swap roles</Button>
            {known.platform && questioned.platform && <span className={k.runHint}>{dirText(known.platform, questioned.platform)}</span>}
            {formProblem && (
              <span className={k.problem} role="alert">
                {formProblem}
              </span>
            )}
          </div>
        </form>
        <RunFacts
          def={def}
          scope="Not scoped: the two sides below"
          inputs={active ? `${sideText(active.known)}; ${sideText(active.questioned)}` : "None selected"}
          run={status}
        />
      </Panel>

      <Panel title="Specifications" titleId="xp-list-h" meta={`${specs.length}`} flush>
        {state.kind !== "ready" && !data ? (
          <LoadState state={state} what="specifications" onRetry={retry} />
        ) : (
          <DataTable
            caption="Declared cross-platform specifications"
            hideCaption
            columns={specCols}
            rows={specs}
            rowKey={(s) => s.spec_id}
            activeKey={xs}
            onActiveChange={(key) => go({ merge: { xs: key ?? "" } })}
            empty="No specification declared yet."
            data-testid="xp-specs"
          />
        )}
      </Panel>

      {active && (
        <Panel title="Eligibility" titleId="xp-elig-h" meta={p ? ELIGIBILITY[p.eligibility]?.text : undefined} flush>
          {!p ? (
            <LoadState state={eligState} what="eligibility" onRetry={eligRetry} />
          ) : (
            <>
              <div className={x.verdictless} data-testid="xp-eligibility" data-eligibility={p.eligibility}>
                <p>
                  <span className={k.tone} data-tone={ELIGIBILITY[p.eligibility]?.tone}>
                    {ELIGIBILITY[p.eligibility]?.text}
                  </span>{" "}
                  {dirText(p.spec.direction.known_platform, p.spec.direction.questioned_platform)}.
                </p>
                <p className={k.sub}>{p.withheld}</p>
              </div>
              <DataTable
                caption="Eligibility diagnostics"
                hideCaption
                columns={diagCols}
                rows={[...p.diagnostics]}
                rowKey={(d) => `${d.code}.${d.side}`}
                rowAttrs={(d) => ({ "data-code": d.code, "data-passed": String(d.passed) })}
                data-testid="xp-diagnostics"
              />
              <p className={`${k.sub} ${x.pad}`}>{p.limits}</p>
            </>
          )}
        </Panel>
      )}

      {active && (
        <Inspector title="Specification" subtitle="Cross-platform eligibility" onClose={() => go({ merge: { xs: "" } })}>
          <InspectorSection title="Known">
            <Facts items={sideFacts(active.known, accountLabel)} />
          </InspectorSection>
          <InspectorSection title="Questioned">
            <Facts items={sideFacts(active.questioned, accountLabel)} />
          </InspectorSection>
          <InspectorSection title="Declared">
            <Facts
              items={[
                ["Direction", dirText(active.direction.known_platform, active.direction.questioned_platform)],
                ["Parser", active.parser_version],
                ["Audit position", active.declared_seq],
              ]}
            />
            <Button small onClick={() => void withdraw(active)}>
              Withdraw specification
            </Button>
          </InspectorSection>
        </Inspector>
      )}

      <Enrollment caseId={caseId} record={enrollment} onRecord={setRecord} />
    </div>
  );
}

function sideFacts(s: CrossPlatformSpec["known"], label: (ref: string) => string): [string, string][] {
  return [
    ["Exhibit", s.exhibit.file_id],
    ["Account", label(s.account_ref)],
    ["Platform", PLATFORM_TEXT[s.platform] ?? s.platform],
    ["Register", REGISTER_TEXT[s.writing_register] ?? s.writing_register],
  ];
}

type Source = { file_id: string; importer: string; file_sha256: string; parse_revision: string };

function SideFields({
  legend,
  value,
  onChange,
  sources,
  accounts,
}: {
  legend: string;
  value: SideForm;
  onChange: (v: SideForm) => void;
  sources: Source[];
  accounts: { ref: string; label: string; fileId: string; n: number }[];
}) {
  const mine = accounts.filter((a) => a.fileId === value.file);
  return (
    <fieldset className={x.side}>
      <legend>{legend}</legend>
      <div className={k.controls}>
        <Control label="Exhibit">
          <select
            aria-label={`${legend} exhibit`}
            className={k.select}
            value={value.file}
            onChange={(e) => {
              const src = sources.find((s) => s.file_id === e.target.value);
              onChange({ ...value, file: e.target.value, account: "", platform: (src && FORMAT_PLATFORM[src.importer]) || value.platform });
            }}
          >
            <option value="">Choose</option>
            {sources.map((s) => (
              <option key={s.file_id} value={s.file_id}>
                {s.file_id} ({s.importer})
              </option>
            ))}
          </select>
        </Control>
        <Control label="Account">
          <select aria-label={`${legend} account`} className={k.select} value={value.account} disabled={!value.file} onChange={(e) => onChange({ ...value, account: e.target.value })}>
            <option value="">Choose</option>
            {mine.map((a) => (
              <option key={a.ref} value={a.ref}>
                {a.label} ({a.n})
              </option>
            ))}
          </select>
        </Control>
        <Control label="Platform">
          <select aria-label={`${legend} platform`} className={k.select} value={value.platform} onChange={(e) => onChange({ ...value, platform: e.target.value as Platform })}>
            <option value="">Choose</option>
            {PLATFORMS.map(([v, t]) => (
              <option key={v} value={v}>
                {t}
              </option>
            ))}
          </select>
        </Control>
        <Control label="Register">
          <select aria-label={`${legend} register`} className={k.select} value={value.register} onChange={(e) => onChange({ ...value, register: e.target.value as WritingRegister })}>
            {REGISTERS.map(([v, t]) => (
              <option key={v} value={v}>
                {t}
              </option>
            ))}
          </select>
        </Control>
      </div>
    </fieldset>
  );
}

