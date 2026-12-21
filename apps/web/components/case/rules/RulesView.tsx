"use client";

// Analysis > Rule matching (gap 13, experimental). The examiner imports read-only, versioned
// Sigma or YARA rule profiles they wrote, picks a bounded set of exhibits and runs one profile.
// Layout as the other analysis modules: the outlined notice with the unmet gate; Profiles (the
// pinned engines, import, the profile table and its rules); Run (the exhibits to scan); results
// (every exhibit's status, the outcome per rule, the review candidates); the selected candidate
// in the inspector with its rule hash and cited byte offsets. A match is a candidate for review
// in the original, never a finding. Ids, codes, counts and offsets only: no record values.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { errorText } from "@/lib/api/client";
import {
  OUTCOME_TEXT,
  REFUSAL_TEXT,
  TARGET_REASON_TEXT,
  TARGET_STATUS_TEXT,
  ruleMatchApi,
  type MatchCitation,
  type RuleCandidate,
  type RuleInfo,
  type RuleProfilesResponse,
  type RuleRunResponse,
  type RuleTarget,
} from "@/lib/api/ruleMatch";
import { useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, DataTable, EvidenceRef, Facts, HelpTip, Inspector, InspectorSection, Panel, type Column } from "@/components/ui";
import { ErrorLine, ExamPage, ModuleNotice, Tally, examClass as x } from "../examine/ExamParts";

const short = (h: string) => h.slice(0, 12);
const ruleName = (r: RuleInfo) => r.rule_id ?? `Rule ${r.ordinal + 1}`;

function citationText(c: MatchCitation): string {
  const at = `bytes ${c.byte_offset}–${c.byte_offset + c.byte_length}`;
  return c.kind === "record" ? `line ${c.line}, ${at}` : `${c.string_id} at ${at}`;
}

export default function RulesView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const profileKey = w.loc.params.rmp ?? null;
  const candKey = w.loc.params.rmc ?? null;
  const [list, setList] = useState<RuleProfilesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [targets, setTargets] = useState<Set<string>>(new Set());
  const [run, setRun] = useState<RuleRunResponse | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const load = useCallback(
    () =>
      ruleMatchApi
        .list(caseId)
        .then(setList)
        .catch((e: unknown) => setError(errorText(e, "The rule profiles could not be read."))),
    [caseId],
  );
  useEffect(() => {
    void load();
  }, [load, w.epoch]);

  const profiles = useMemo(() => list?.profiles ?? [], [list]);
  const profile = profiles.find((p) => p.profile_id === profileKey) ?? null;
  const exhibits = useMemo(() => (w.manifest?.exhibits ?? []).map((e) => ({ id: e.source.file_id, kind: e.artifact_kind, n: e.n_bytes })), [w.manifest]);
  const maxTargets = profile?.limits.max_targets ?? 0;
  const sameRun = run && profile && run.result.payload.profile.profile_id === profile.profile_id ? run : null;
  const candidate = sameRun?.result.payload.candidates.find((c) => c.candidate_id === candKey) ?? null;

  const pick = (id: string | null) => {
    setRun(null);
    w.go({ merge: { rmp: id ?? "", rmc: "" } });
  };

  const importProfile = async (file: File) => {
    setBusy(true);
    setError(null);
    try {
      const info = await ruleMatchApi.importProfile(caseId, file);
      await load();
      pick(info.profile_id);
    } catch (e) {
      setError(errorText(e, "The profile could not be imported."));
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  const remove = async () => {
    if (!profile) return;
    setBusy(true);
    setError(null);
    try {
      await ruleMatchApi.remove(caseId, profile.profile_id);
      pick(null);
      await load();
    } catch (e) {
      setError(errorText(e, "The profile could not be removed."));
    } finally {
      setBusy(false);
    }
  };

  const doRun = async () => {
    if (!profile) return;
    setBusy(true);
    setError(null);
    try {
      const ids = exhibits.map((e) => e.id).filter((id) => targets.has(id));
      setRun(await ruleMatchApi.run(caseId, profile.profile_id, ids, w.manifest?.snapshot.snapshot_id));
      w.go({ merge: { rmc: "" } });
    } catch (e) {
      setError(errorText(e, "The profile could not be run."));
    } finally {
      setBusy(false);
    }
  };

  const openExhibit = (fid: string) => w.go({ tab: "evidence", scope: { fileIds: [fid] } }, true);

  const profileCols: Column<(typeof profiles)[number]>[] = [
    { id: "name", header: "Profile", cell: (p) => p.name, sortValue: (p) => p.name },
    { id: "version", header: "Version", cell: (p) => p.version, nowrap: true },
    { id: "engine", header: "Engine", cell: (p) => `${p.engine.name} ${p.engine.version}`, nowrap: true },
    { id: "rules", header: "Rules loaded", cell: (p) => `${p.n_loaded} of ${p.rules.length}`, align: "end", nowrap: true },
    { id: "sha", header: "File SHA-256", cell: (p) => short(p.file_sha256), mono: true, nowrap: true },
  ];
  const ruleCols: Column<RuleInfo>[] = [
    { id: "n", header: "#", cell: (r) => r.ordinal + 1, sortValue: (r) => r.ordinal, align: "end", width: "48px" },
    { id: "id", header: "Rule id", cell: (r) => ruleName(r), mono: true },
    { id: "title", header: "Title", cell: (r) => r.title ?? "–" },
    { id: "declared", header: "Declared status", cell: (r) => r.declared_status ?? "–", nowrap: true },
    { id: "load", header: "Loaded", cell: (r) => (r.load_status === "loaded" ? "Loaded" : `Refused: ${REFUSAL_TEXT[r.refusal ?? ""] ?? r.refusal}`) },
    { id: "sha", header: "Rule SHA-256", cell: (r) => short(r.rule_sha256), mono: true, nowrap: true },
  ];
  const targetCols: Column<RuleTarget>[] = [
    { id: "file", header: "Exhibit", cell: (t) => t.file_id, mono: true, width: "80px" },
    { id: "status", header: "Status", cell: (t) => TARGET_STATUS_TEXT[t.status], nowrap: true },
    {
      id: "reason",
      header: "Reason",
      cell: (t) => (t.reason ? `${TARGET_REASON_TEXT[t.reason] ?? t.reason}${t.reason_line ? ` (line ${t.reason_line})` : ""}` : "–"),
    },
    { id: "records", header: "Records", cell: (t) => t.n_records ?? "–", align: "end" },
    { id: "cands", header: "Candidates", cell: (t) => t.n_candidates, align: "end" },
  ];
  const rulesById = new Map((profile?.rules ?? []).map((r) => [r.ordinal, r]));
  const candCols: Column<RuleCandidate>[] = [
    { id: "rule", header: "Rule", cell: (c) => c.rule_id, mono: true },
    { id: "title", header: "Title", cell: (c) => rulesById.get(c.rule_ordinal)?.title ?? "–" },
    { id: "file", header: "Exhibit", cell: (c) => c.file_id, mono: true, nowrap: true },
    { id: "hits", header: "Hits", cell: (c) => c.n_hits, sortValue: (c) => c.n_hits, align: "end" },
    { id: "first", header: "First cited", cell: (c) => (c.citations[0] ? citationText(c.citations[0]) : "condition only"), nowrap: true },
  ];
  const outcomes = sameRun?.result.payload.outcomes ?? [];
  const outcomeRows = profile?.rules.filter((r) => r.load_status === "loaded") ?? [];
  const runFiles = sameRun?.result.payload.targets.map((t) => t.file_id) ?? [];

  return (
    <ExamPage testId="rules">
      <ModuleNotice id="rules">A match is an examiner-review candidate: open the original and decide. Nothing here is added to Findings.</ModuleNotice>
      <Panel
        title="Rule profiles"
        titleId="rules-profiles-h"
        meta={list ? `${profiles.length}` : undefined}
        help={
          <HelpTip title="Rule profiles">
            A profile is a YAML file (format ryuzaki-rule-profile-v1) of rules you wrote, for one engine. It is read-only once imported: a change is a new
            version. Sigma rules run on Ryuzaki&apos;s bounded Sigma subset against one log schema (process-creation events exported as JSON Lines); YARA
            rules run on the pinned yara-python engine, without modules or includes. A rule outside what the engine supports is listed as refused, with why.
          </HelpTip>
        }
        actions={
          <>
            <input
              ref={fileRef}
              type="file"
              accept=".yaml,.yml,application/yaml,text/yaml"
              aria-label="Rule profile file"
              hidden
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) void importProfile(f);
              }}
            />
            <Button small icon="plus" disabled={busy} onClick={() => fileRef.current?.click()}>
              Import profile
            </Button>
          </>
        }
        flush
      >
        {list && (
          <p className={`${x.note} ${x.pad}`} data-testid="rules-engines">
            Engines:{" "}
            {list.engines
              .map((e) =>
                e.available
                  ? `${e.name} ${e.installed_version}${e.library_version ? ` (libyara ${e.library_version})` : ""}`
                  : `${e.name} pinned ${e.pinned_version}: unavailable (${e.reason === "version_mismatch" ? `${e.installed_version} installed` : "not installed"})`,
              )
              .join(" · ")}
          </p>
        )}
        <ErrorLine>{error}</ErrorLine>
        {list && !profiles.length ? (
          <AvailabilityState kind="empty" title="No rule profiles yet.">
            Import a profile of your own Sigma or YARA rules. No rule pack ships with Ryuzaki.
          </AvailabilityState>
        ) : (
          <DataTable
            caption="Rule profiles of the case"
            hideCaption
            columns={profileCols}
            rows={profiles}
            rowKey={(p) => p.profile_id}
            activeKey={profileKey}
            onActiveChange={(k) => pick(k)}
          />
        )}
      </Panel>
      {profile && (
        <Panel
          title={`${profile.name} ${profile.version}`}
          titleId="rules-rules-h"
          meta={`${profile.n_loaded} of ${profile.rules.length} rules loaded`}
          actions={
            <Button small variant="ghost" disabled={busy} onClick={() => void remove()}>
              Remove profile
            </Button>
          }
          flush
        >
          <p className={`${x.note} ${x.pad}`}>
            {profile.log_schema ? `Log schema ${profile.log_schema}. ` : "Any exhibit bytes. "}
            Limits: {profile.limits.max_targets} exhibits, {profile.limits.max_target_bytes.toLocaleString()} bytes each,{" "}
            {profile.limits.max_candidates} candidates, {profile.limits.max_citations} citations per candidate.
          </p>
          <DataTable caption="Rules in the profile" hideCaption columns={ruleCols} rows={[...profile.rules]} rowKey={(r) => String(r.ordinal)} />
        </Panel>
      )}
      {profile && (
        <Panel title="Run" titleId="rules-run-h" meta={`${targets.size} of at most ${maxTargets} exhibits`}>
          {exhibits.length ? (
            <fieldset className={x.group} aria-label="Exhibits to scan">
              <div className={x.fields}>
                {exhibits.map((e) => (
                  <label key={e.id} className={x.cellCheck}>
                    <input
                      type="checkbox"
                      checked={targets.has(e.id)}
                      disabled={!targets.has(e.id) && targets.size >= maxTargets}
                      onChange={(ev) => {
                        const next = new Set(targets);
                        if (ev.target.checked) next.add(e.id);
                        else next.delete(e.id);
                        setTargets(next);
                      }}
                    />{" "}
                    {e.id} <span className={x.muted}>({e.kind}, {e.n.toLocaleString()} bytes)</span>
                  </label>
                ))}
              </div>
            </fieldset>
          ) : (
            <AvailabilityState kind="empty" title="No exhibits in the case." />
          )}
          <div className={x.formActions}>
            <Button variant="primary" disabled={busy || !targets.size || profile.n_loaded === 0} onClick={() => void doRun()}>
              Run profile
            </Button>
            <Tally>{profile.n_loaded === 0 ? "No rule of this profile loaded." : "Reads the kept bytes; nothing leaves this machine."}</Tally>
          </div>
        </Panel>
      )}
      {sameRun && (
        <>
          <Panel
            title="Exhibits"
            titleId="rules-targets-h"
            meta={sameRun.result.status === "ready" ? "all scanned" : `partial: ${sameRun.result.reasons.join(", ")}`}
            flush
          >
            <DataTable caption="Exhibit statuses of the run" hideCaption columns={targetCols} rows={[...sameRun.result.payload.targets]} rowKey={(t) => t.file_id} />
          </Panel>
          <Panel title="Outcome per rule" titleId="rules-outcomes-h" flush>
            <DataTable
              caption="Outcome of each loaded rule on each exhibit"
              hideCaption
              columns={[
                { id: "rule", header: "Rule", cell: (r: RuleInfo) => ruleName(r), mono: true },
                ...runFiles.map((f) => ({
                  id: f,
                  header: f,
                  cell: (r: RuleInfo) => OUTCOME_TEXT[outcomes.find((o) => o.rule_ordinal === r.ordinal && o.file_id === f)?.outcome ?? "not_evaluated"],
                  nowrap: true,
                })),
              ]}
              rows={outcomeRows}
              rowKey={(r) => String(r.ordinal)}
            />
          </Panel>
          <Panel
            title="Review candidates"
            titleId="rules-candidates-h"
            meta={`${sameRun.result.payload.candidates.length}${sameRun.result.payload.candidates_truncated ? " (cap reached)" : ""}`}
            help={
              <HelpTip title="Review candidates">
                Each row is a rule that matched an exhibit, with the byte offsets it cites. It is a candidate for you to check in the original: never a
                finding, and a rule&apos;s match says nothing about who did what.
              </HelpTip>
            }
            flush
          >
            <DataTable
              caption="Rule matches to review"
              hideCaption
              columns={candCols}
              rows={[...sameRun.result.payload.candidates]}
              rowKey={(c) => c.candidate_id}
              activeKey={candKey}
              onActiveChange={(k) => w.go({ merge: { rmc: k ?? "" } })}
              empty="No rule matched the scanned exhibits."
            />
          </Panel>
        </>
      )}
      {candidate && profile && (
        <Inspector title={candidate.rule_id} subtitle="Rule matching · review candidate" onClose={() => w.go({ merge: { rmc: "" } })}>
          <InspectorSection title="Candidate">
            <Facts
              items={[
                ["Status", "Examiner-review candidate"],
                ["Rule", rulesById.get(candidate.rule_ordinal)?.title ?? candidate.rule_id],
                ["Declared status", rulesById.get(candidate.rule_ordinal)?.declared_status ?? "–"],
                ["Rule SHA-256", <span key="r" className={x.mono}>{short(candidate.rule_sha256)}</span>],
                ["Profile", `${profile.name} ${profile.version} (${short(profile.file_sha256)})`],
                ["Engine", `${sameRun?.result.payload.engine.name} ${sameRun?.result.payload.engine.version}`],
                ["Hits", `${candidate.n_hits}${candidate.citations_truncated ? `, first ${candidate.citations.length} cited` : ""}`],
              ]}
            />
          </InspectorSection>
          <InspectorSection title="Exhibit">
            <EvidenceRef value={candidate.file_id} label={short(candidate.file_sha256)} onOpen={() => openExhibit(candidate.file_id)} openLabel="Open in Evidence" />
          </InspectorSection>
          <InspectorSection title="Cited offsets">
            {candidate.citations.length ? (
              <ul className={x.list} data-testid="rules-citations">
                {candidate.citations.map((c, i) => (
                  <li key={i}>
                    {citationText(c)}
                    {c.fields.length ? ` · fields ${c.fields.join(", ")}` : ""}
                  </li>
                ))}
              </ul>
            ) : (
              <p className={x.note}>The rule&apos;s condition holds for the whole file; it cites no string.</p>
            )}
          </InspectorSection>
        </Inspector>
      )}
    </ExamPage>
  );
}
