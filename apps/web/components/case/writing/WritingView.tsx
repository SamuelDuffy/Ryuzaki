"use client";

// Analysis > Writing characteristics (Phase 09): descriptive only. Setup (which messages, the
// declared language, the reuse sensitivity) and the run's scope, inputs, status and validation
// above; the features in registry order below, each a pooled ratio with its numerator,
// denominator and units, unavailable rows kept (never zero). A feature opens in the inspector
// with its contributing records, which open in Evidence (the audited message view). There is no
// comparable reference, so nothing here says whether a value is usual or distinctive.
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type { CaseWritingFeaturesResponse, FeatureRow, MessageRef, WritingSensitivity } from "@/lib/api/types";
import { messageParam, refKey } from "@/lib/evidenceView";
import { moduleQuery, scopeSansCoverage, shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  Button,
  DataTable,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  useShortcuts,
  type Column,
} from "@/components/ui";
import { analysisModule, Control, Counts, LoadState, PartialSources, RunFacts, Segmented, kit as k, num, policyText, type RunStatus } from "../analysis/kit";

const UNAVAILABLE: Record<string, string> = {
  no_applicable_messages: "no message it applies to",
  language_not_declared: "needs a declared language",
  language_not_supported: "not available for this language",
};
const CANNOT: Record<string, string> = {
  too_few_blocks: "too few messages to estimate",
  feature_unavailable: "feature unavailable",
  undefined_in_resamples: "undefined in resamples",
};
const ELIGIBILITY = [
  ["scoring_eligible", "Scoring-eligible"],
  ["all_messages", "All messages"],
] as const;
const APPLICABILITY = [
  ["applicable", "Applies"],
  ["not_applicable", "Does not apply"],
  ["all", "All"],
] as const;

type Payload = CaseWritingFeaturesResponse["result"]["payload"];
type Stability = Payload["stability"]["rows"][number];
const featureName = (n: string) => n.replace(/_/g, " ");

function halvesText(s: Stability): string {
  return s.uncertainty.state === "estimated" ? `[${num(s.uncertainty.lower)}, ${num(s.uncertainty.upper)}]` : (CANNOT[s.uncertainty.reason ?? ""] ?? "no interval");
}

/** First half to second with its interval; the reason alone when neither half has a value. */
function Halves({ s }: { s: Stability | undefined }) {
  if (!s) return <>–</>;
  if (s.first.rate == null && s.second.rate == null) return <span className={k.small}>{CANNOT[s.uncertainty.reason ?? ""] ?? "no value in either half"}</span>;
  return (
    <>
      {num(s.first.rate)} → {num(s.second.rate)} <span className={k.small}>{halvesText(s)}</span>
    </>
  );
}

type Rec = { ref: MessageRef; account_ref: string; utc: string | null; status: string; numerator: number; denominator: number; applicable: boolean };
type Page = { rows: Rec[]; total: number; next: string | null };

/** The records that contribute to one feature, a page at a time (inspector). */
function FeatureRecords({ row, snapshot }: { row: FeatureRow; snapshot: string }) {
  const w = useWorkspace();
  const { caseData, loc, go, accounts } = w;
  const tz = loc.scope.tz;
  const applicability = loc.params.wa ?? "applicable";
  const [page, setPage] = useState<{ key: string; data: Page } | null>(null);
  const [err, setErr] = useState("");
  const label = (ref: string) => accounts?.list.find((a) => a.ref === ref)?.label ?? `account ${ref.slice(0, 6)}`;
  const key = JSON.stringify([row.name, applicability, scopeSansCoverage(loc.scope), loc.params.we, loc.params.wl, w.epoch]);
  const load = useCallback(
    async (cursor: string | null): Promise<Page> => {
      const r = await api.writingFeatureRecords(caseData.case_id, {
        ...moduleQuery(loc.scope, w.pin),
        snapshotId: w.pin.current ?? snapshot,
        feature: row.name,
        applicability,
        eligibility: loc.params.we ? "all_messages" : undefined,
        language: loc.params.wl,
        limit: 50,
        cursor: cursor ?? undefined,
      });
      return {
        rows: r.records.map((x) => ({ ref: x.ref, account_ref: x.account_ref, utc: x.timestamp.utc ?? null, status: x.timestamp.status, numerator: x.numerator, denominator: x.denominator, applicable: x.applicable })),
        total: r.n_records,
        next: r.next_cursor ?? null,
      };
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` names everything the page depends on
    [key],
  );
  useEffect(() => {
    let live = true;
    setErr("");
    load(null)
      .then((d) => live && setPage({ key, data: d }))
      .catch((x: unknown) => live && setErr(errorText(x, "The records could not be read.")));
    return () => {
      live = false;
    };
  }, [key, load]);
  const data = page?.key === key ? page.data : null;
  const more = async () => {
    if (!data?.next) return;
    try {
      const p = await load(data.next);
      setPage((cur) => (cur && cur.key === key ? { key, data: { ...p, rows: [...cur.data.rows, ...p.rows] } } : cur));
    } catch (x) {
      setErr(errorText(x, "The records could not be read."));
    }
  };
  const open = (r: MessageRef) => go({ tab: "evidence", merge: messageParam(r) }, true);
  const cols: Column<Rec>[] = [
    { id: "t", header: "Time", cell: (x) => <Timestamp value={x.utc} zone={tz} style="short" assumed={x.status === "assumed"} />, nowrap: true, width: "38%" },
    { id: "ref", header: "Message", cell: (x) => <span className={k.mono}>{x.ref.file_id} row {x.ref.row_index}</span>, nowrap: true },
    { id: "who", header: "Account", cell: (x) => label(x.account_ref), nowrap: true },
    { id: "n", header: "Numerator", cell: (x) => num(x.numerator), align: "end", width: "84px" },
    {
      id: "d",
      header: `Denominator (${row.denominator_unit})`,
      headerText: "Denominator",
      cell: (x) => (x.applicable ? num(x.denominator) : "does not apply"),
      align: "end",
      width: "100px",
    },
    {
      id: "open",
      header: <span className={k.small}>Open</span>,
      headerText: "Open",
      cell: (x) => (
        <Button variant="ghost" small icon="external" label={`Open ${x.ref.file_id} row ${x.ref.row_index} in Evidence`} onClick={() => open(x.ref)} />
      ),
      width: "40px",
    },
  ];
  return (
    <InspectorSection title={data ? `Contributing records · ${data.total}` : "Contributing records"}>
      <div className={k.insp} data-testid="feature-records">
        <Segmented label="Applicability" options={APPLICABILITY} value={applicability} onChange={(v) => go({ merge: { wa: v === "applicable" ? undefined : v } })} />
        <p className={k.sub} aria-live="polite">
          {data && `${data.total} records · `}
          {!data && !err && "Reading the records… · "}
          times in {tz}. Text opens in Evidence (audited).
        </p>
        {err && <AvailabilityState kind="error" inline title={err} />}
        {data && (
          <DataTable
            caption={`Records contributing to ${featureName(row.name)}`}
            hideCaption
            columns={cols}
            rows={data.rows}
            rowKey={(x) => refKey(x.ref)}
            onOpen={(x) => open(x.ref)}
            rowAttrs={(x) => ({ "data-record": `${x.ref.file_id}:${x.ref.row_index}` })}
            empty={<span data-state="empty">No records.</span>}
          />
        )}
        {data?.next && (
          <Button small onClick={() => void more()}>
            Show more ({data.total - data.rows.length} left)
          </Button>
        )}
      </div>
    </InspectorSection>
  );
}

export default function WritingView() {
  const def = analysisModule("writing");
  const w = useWorkspace();
  const { caseData, loc, go } = w;
  const scope = loc.scope;
  const eligibility = loc.params.we ? "all_messages" : "scoring_eligible";
  const language = loc.params.wl;
  const sensitive = loc.params.ws === "1";
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const key = caseData.files.length && !badDates ? JSON.stringify([caseData.case_id, scopeSansCoverage(scope), eligibility, language ?? "", sensitive]) : null;
  const [state, retry] = useLoad<CaseWritingFeaturesResponse & { sensitivity?: WritingSensitivity }>(
    key,
    () =>
      api.writingFeatures(caseData.case_id, {
        ...moduleQuery(scope, w.pin),
        eligibility,
        language,
        sensitivity: sensitive ? "exclude_verified_reuse" : undefined,
      }),
    "The writing features could not be read.",
  );
  const data = shown(state);
  const p = data?.result.payload;
  const row = p?.features.find((f) => f.name === loc.params.wf) ?? null;
  const sens = sensitive ? data?.sensitivity : undefined;
  const sensRows = useMemo(() => new Map((sens?.profile.features ?? []).map((r) => [r.name, r])), [sens]);
  const whole = sens?.slices[0];
  const stab = useMemo(() => new Map((p?.stability.rows ?? []).map((r) => [r.name, r])), [p]);
  const select = (name: string | null) => go({ merge: { wf: name ?? undefined, wa: undefined } });

  useShortcuts(
    useMemo(
      () => [
        { keys: "e", label: "Writing: switch scoring-eligible / all messages", group: "Writing characteristics", run: () => go({ merge: { we: loc.params.we ? undefined : "all" } }) },
        { keys: "v", label: "Writing: toggle the reuse sensitivity", group: "Writing characteristics", run: () => go({ merge: { ws: sensitive ? undefined : "1" } }) },
      ],
      [go, loc.params.we, sensitive],
    ),
  );

  if (!caseData.files.length)
    return (
      <div className={k.view} data-testid="writing-features">
        <AvailabilityState kind="empty" title="No exhibits yet. Add one to describe its writing." data-state="empty" />
      </div>
    );

  let run: RunStatus = { text: "Not read yet", tone: "muted" };
  if (badDates) run = { text: "Date range is reversed", tone: "danger" };
  else if (state.kind === "loading") run = { text: "Measuring…", tone: "muted" };
  else if (state.kind === "error" || state.kind === "unavailable") run = { text: "Failed", tone: "danger" };
  else if (state.kind === "stale") run = { text: "Exhibits changed", tone: "warn" };
  else if (data?.result.status === "insufficient") run = { text: "Insufficient: nothing measurable", tone: "warn" };
  else if (p) run = { text: `Measured ${p.volume.n_eligible} of ${p.volume.n_parsed_in_scope} messages`, tone: "ok", note: policyText(p.policy.include_assumed_times ? "explicit_and_assumed" : "explicit_only") };

  const cols: Column<FeatureRow>[] = [
    {
      id: "name",
      header: "Feature",
      cell: (f) => (
        <span title={f.definition}>
          <span className={k.cellMain}>
            {featureName(f.name)}
            {f.thin && f.status === "available" && <span className={k.tag}>few messages</span>}
          </span>
          <span className={k.cellSub}>{f.group}</span>
        </span>
      ),
      width: "24%",
    },
    { id: "value", header: "Value", cell: (f) => (f.status === "available" ? num(f.rate) : "unavailable"), align: "end", width: "96px" },
    { id: "units", header: "Units", cell: (f) => <span className={k.small}>{f.status === "available" ? f.units : (UNAVAILABLE[f.reason ?? ""] ?? f.reason)}</span> },
    {
      id: "nd",
      header: "Numerator / denominator",
      cell: (f) =>
        f.status === "available" ? (
          <span className={k.num}>
            {num(f.numerator, 1)} / {num(f.denominator, 1)} <span className={k.small}>{f.denominator_unit}</span>
          </span>
        ) : (
          "–"
        ),
      align: "end",
    },
    { id: "applies", header: "Applies to", cell: (f) => `${f.n_applicable} of ${f.n_eligible}`, align: "end", width: "100px", nowrap: true },
    ...(sens
      ? [
          {
            id: "sens",
            header: "Without verified reuse",
            cell: (f: FeatureRow) => {
              const x = sensRows.get(f.name);
              if (!x || x.status !== "available") return <span data-testid="sensitivity-cell">unavailable</span>;
              return (
                <span data-testid="sensitivity-cell" className={k.num}>
                  {num(x.rate)}{" "}
                  <span className={k.small}>
                    {num(x.numerator, 1)} / {num(x.denominator, 1)}, {x.n_applicable} of {x.n_eligible}
                  </span>
                </span>
              );
            },
            align: "end" as const,
          },
        ]
      : []),
    { id: "halves", header: "First half → second", cell: (f) => <Halves s={stab.get(f.name)} />, align: "end" },
    {
      id: "rec",
      header: <span className={k.small}>Records</span>,
      headerText: "Records",
      cell: (f) =>
        f.status === "available" ? (
          <button
            type="button"
            className={k.linkBtn}
            aria-pressed={row?.name === f.name}
            aria-label={`Records for ${featureName(f.name)}`}
            onClick={(e) => {
              e.stopPropagation();
              select(row?.name === f.name ? null : f.name);
            }}
          >
            Records
          </button>
        ) : null,
      width: "72px",
    },
  ];

  return (
    <div className={k.view} data-testid="writing-features">
      <Panel
        title="Setup"
        titleId="wf-setup-h"
        help={
          <HelpTip title="Writing characteristics">
            Pools every applicable message in the scope into one ratio per feature (sum of numerators over sum of denominators). Descriptive only:
            there is no comparable reference, so nothing here says whether a value is usual or distinctive, and nothing enters a comparison.
            Inputs: the case scope (filters column) and the choices here.
          </HelpTip>
        }
      >
        <div className={k.setup}>
          <div className={k.controls}>
            <Control label="Messages measured">
              <Segmented label="Messages measured" options={ELIGIBILITY} value={eligibility} onChange={(v) => go({ merge: { we: v === "all_messages" ? "all" : undefined } })} />
            </Control>
            <Control label="Language">
              <select className={k.select} aria-label="Language" value={language ?? ""} onChange={(x) => go({ merge: { wl: x.target.value || undefined } })}>
                <option value="">Not declared</option>
                <option value="en">English (declared)</option>
              </select>
            </Control>
            <Control label="Sensitivity">
              <Button
                small
                className={k.toggle}
                aria-pressed={sensitive}
                data-testid="sensitivity-toggle"
                onClick={() => go({ merge: { ws: sensitive ? undefined : "1" } })}
              >
                Sensitivity: exclude verified reuse
              </Button>
            </Control>
            <HelpTip title="Sensitivity" align="end">
              Measures again without the complete messages that carry a verified reused passage (templates count as reuse), to show how much
              recurring text drives each value. Descriptive only, not a correction or a reference.
            </HelpTip>
          </div>
          <RunFacts
            def={def}
            inputs={
              <>
                {eligibility === "all_messages" ? "All messages" : "Scoring-eligible messages"}
                <small>Language {language ? `${language} (declared)` : "not declared"}{sensitive ? " · without verified reuse" : ""}</small>
              </>
            }
            run={run}
          />
        </div>
      </Panel>

      <Panel
        title="Writing features"
        titleId="wf-h"
        meta={p ? `${p.features.length} features · registry ${p.registry_version}` : undefined}
        actions={<span className={k.small}>Descriptive only</span>}
        flush
      >
        <div className={k.body}>
          <LoadState state={state} what="writing features" onRetry={retry} />
          {data && p && (
            <>
              <PartialSources sources={data.sources} />
              <p className={k.statement} data-testid="no-reference">
                <b>No comparable reference</b>
                <span>
                  {p.statement} Not claimed: {p.not_claimed.join(", ").replace(/_/g, " ")}.
                </span>
              </p>
              <Counts
                label="Messages measured"
                items={[
                  ["Messages in scope", p.volume.n_parsed_in_scope],
                  ["Measured", p.volume.n_eligible],
                  ["Excluded", p.volume.n_excluded],
                  ["Word tokens", p.volume.n_tokens],
                  ["Accounts", p.volume.n_accounts],
                ]}
              />
              {sens && whole && (
                <p className={k.statement} data-testid="sensitivity-note">
                  <b>
                    Sensitivity: {whole.n_excluded} of {whole.n_baseline_eligible} measured messages left out, {whole.n_retained} kept
                  </b>
                  <span>
                    Left out: complete messages that carry a verified reused passage (
                    {whole.exclusions.map((x) => `${x.count} ${x.reuse_class.replace(/_/g, " ")}`).join(", ") || "none"}). Templates count as reuse.
                    Descriptive only, not a correction or a reference.
                    {sens.policy.reuse_partial && " The reuse search was bounded, so some reused messages may remain."} Policy {sens.policy.version},
                    reuse engine {sens.policy.reuse_revision}.
                  </span>
                  {sens.slices.length > 2 && (
                    <span className={k.small} data-testid="sensitivity-slices">
                      By account:{" "}
                      {sens.slices
                        .slice(1)
                        .map((x) => `${w.accounts?.list.find((a) => a.ref === x.account_ref)?.label ?? `account ${(x.account_ref ?? "").slice(0, 6)}`} ${x.n_excluded} of ${x.n_baseline_eligible}`)
                        .join("; ")}
                    </span>
                  )}
                </p>
              )}
              {data.result.status === "insufficient" && (
                <AvailabilityState kind="insufficient" inline title="No message in this scope can be measured." data-state="insufficient" />
              )}
            </>
          )}
        </div>
        {data && p && (
          <>
            <DataTable
              caption="Writing features in registry order"
              hideCaption
              columns={cols}
              rows={p.features}
              rowKey={(f) => f.name}
              activeKey={row?.name ?? null}
              onActiveChange={(name, f) => f && f.status === "available" && name !== row?.name && select(name)}
              onOpen={(f) => f.status === "available" && select(f.name)}
              rowLabel={(f) => featureName(f.name)}
              rowAttrs={(f) => ({ "data-feature": f.name, "data-status": f.status })}
            />
            <p className={k.foot}>
              Stability halves:{" "}
              {p.stability.status === "available"
                ? `${p.stability.first_half.n_messages} + ${p.stability.second_half.n_messages} messages by time`
                : `not estimated (${(p.stability.reason ?? "too few dated messages").replace(/_/g, " ")})`}
              {p.stability.first_half.start_utc && (
                <>
                  {" "}
                  · <Timestamp value={p.stability.first_half.start_utc} zone={scope.tz} style="date" /> to{" "}
                  <Timestamp value={p.stability.first_half.end_utc ?? p.stability.first_half.start_utc} zone={scope.tz} style="date" /> against{" "}
                  <Timestamp value={p.stability.second_half.start_utc} zone={scope.tz} style="date" /> to{" "}
                  <Timestamp value={p.stability.second_half.end_utc} zone={scope.tz} style="date" />
                </>
              )}{" "}
              · {p.stability.n_undated_or_unusable} undated or unusable · <span data-testid="policy">{policyText(p.policy.include_assumed_times ? "explicit_and_assumed" : "explicit_only")}</span>.
              Rows with fewer than {p.thin_below} applicable messages are marked.
            </p>
          </>
        )}
      </Panel>

      {row && data && p && (
        <Inspector title={featureName(row.name)} subtitle="Writing characteristics · descriptive" onClose={() => select(null)}>
          <InspectorSection title="Feature">
            <p className={k.sub}>{row.definition}</p>
            <Facts
              items={[
                ["Value", row.status === "available" ? `${num(row.rate)} ${row.units}` : "unavailable"],
                ["Numerator / denominator", row.status === "available" ? `${num(row.numerator, 1)} / ${num(row.denominator, 1)} ${row.denominator_unit}` : "–"],
                ["Applies to", `${row.n_applicable} of ${row.n_eligible} messages`],
                ["First half → second", <Halves key="h" s={stab.get(row.name)} />],
                ["Group", row.group],
              ]}
            />
          </InspectorSection>
          <FeatureRecords key={row.name} row={row} snapshot={data.snapshot.snapshot_id} />
        </Inspector>
      )}
    </div>
  );
}
