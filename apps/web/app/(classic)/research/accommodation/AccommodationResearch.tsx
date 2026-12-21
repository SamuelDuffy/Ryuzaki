"use client";

// Settings > Methods and validation > Accommodation (ER08): Codex's exploratory pilot results,
// read-only. Every number comes from the results file the API names (with its SHA-256); when the
// file is absent or malformed the page says so and shows no number. Sample sizes, the measured
// quantity, the population, the alternatives and the unmet HANDOFF gate sit beside the table.
import { useEffect, useState } from "react";
import {
  accommodationApi,
  type AccommodationResearchResponse,
} from "@/lib/api/accommodation";
import { errorText } from "@/lib/api/client";
import {
  AvailabilityState,
  DataTable,
  ExperimentalNotice,
  Facts,
  Panel,
} from "@/components/ui";

type Row = AccommodationResearchResponse["rows"][number];
const n4 = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(4)}`;

export function AccommodationResearch() {
  const [data, setData] = useState<AccommodationResearchResponse | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    accommodationApi
      .research()
      .then((r) => live && setData(r))
      .catch(
        (e: unknown) =>
          live && setErr(errorText(e, "The pilot results could not be read.")),
      );
    return () => {
      live = false;
    };
  }, []);
  const r = data?.results;
  return (
    <div
      style={{ display: "grid", gap: "var(--sp-4)" }}
      data-testid="accommodation-research"
    >
      <h1>Accommodation (ER08)</h1>
      <ExperimentalNotice
        gate={
          data?.gate ??
          "Withheld: no causal influence, identity or general accommodation claim."
        }
      >
        A research diagnostic on a public benchmark archive, not on case
        evidence. It is never shown in a case and supports no finding.
      </ExperimentalNotice>
      {err && <AvailabilityState kind="error" title={err} />}
      {!data && !err && <p role="status">Reading the pilot results…</p>}
      {data && data.status === "unavailable" && (
        <AvailabilityState
          kind="unavailable"
          title="Pilot results unavailable"
          data-state="unavailable"
        >
          {data.reason} Looked for: <code>{data.source}</code>
        </AvailabilityState>
      )}
      {data && r && (
        <>
          <Panel title="Sample" titleId="er08-sample-h">
            <Facts
              items={[
                ["Population", data.population],
                ["Archive rows read", String(r.archive_rows)],
                [
                  "Account pairs with matched replies",
                  String(r.candidate_dyads),
                ],
                [
                  "Met the four-reply and gap rules",
                  String(r.four_replies_and_minimum_gap),
                ],
                [
                  "Disjoint dyads analysed",
                  `${r.disjoint_dyads} of ${r.four_replies_and_minimum_gap}`,
                ],
                [
                  "Median gap between windows",
                  r.median_gap_days == null
                    ? "not reported"
                    : `${r.median_gap_days.toFixed(1)} days`,
                ],
                ["Status", r.status],
              ]}
            />
          </Panel>
          <Panel
            title="Partner-vs-control change"
            titleId="er08-change-h"
            flush
          >
            <p
              className="hint"
              style={{ margin: 0, padding: "var(--sp-3) var(--sp-4)" }}
            >
              {data.quantity} Interval: dyad bootstrap 95%. Tail: two-sided
              paired time-shuffle. Uncalibrated, exploratory.
            </p>
            {data.rows.length ? (
              <DataTable<Row>
                caption="Partner-vs-control change by feature view"
                columns={[
                  {
                    id: "v",
                    header: "Feature view",
                    cell: (x) => x.definition,
                  },
                  {
                    id: "m",
                    header: "Mean change",
                    cell: (x) => n4(x.mean_contrast),
                    align: "end",
                    width: "120px",
                  },
                  {
                    id: "i",
                    header: "95% interval (dyad bootstrap)",
                    cell: (x) =>
                      `[${n4(x.bootstrap_ci95[0])}, ${n4(x.bootstrap_ci95[1])}]`,
                    align: "end",
                  },
                  {
                    id: "p",
                    header: "Shuffle tail",
                    cell: (x) => String(x.two_sided_time_shuffle_tail),
                    align: "end",
                    width: "110px",
                  },
                ]}
                rows={data.rows}
                rowKey={(x) => x.view}
              />
            ) : (
              <AvailabilityState
                kind="insufficient"
                inline
                title="The results file reports no feature views (insufficient data)."
              />
            )}
          </Panel>
        </>
      )}
      {data && (
        <Panel title="Gate and alternatives" titleId="er08-gate-h">
          <Facts
            items={[
              ["Unmet gate (HANDOFF)", data.gate],
              ["Built in the case", data.build_now],
              ["Not claimed", data.not_claimed.join(", ")],
              [
                "Source",
                data.source_sha256 ? (
                  <>
                    <code>{data.source}</code> · SHA-256{" "}
                    <code>{data.source_sha256.slice(0, 16)}</code>
                  </>
                ) : (
                  <code>{data.source}</code>
                ),
              ],
            ]}
          />
          <ul className="hint" aria-label="Other explanations">
            {data.alternatives.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        </Panel>
      )}
    </div>
  );
}
