// The Timeline module against the REAL API on the synthetic Harbour Dispatch exhibits: every
// count drills to its records (bar, brushed run, heatmap cell, undated list, event window) and a
// record opens in the Evidence tab's audited message view. Keyboard brush, DST offset choice,
// stale snapshot, late responses, error and empty states.
import { expect, test, type Page } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { addExhibit, makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const bars = (page: Page) => page.locator("[data-bucket]");
const recordsCount = (page: Page) => page.getByTestId("records-count");
const plural = (n: number) => `${n} record${n === 1 ? "" : "s"}`;

test("timeline: bars, brush, heatmap and undated drill to records; a record opens audited in Evidence", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#timeline`);
  await expect(bars(page).first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("timeline").getByTestId("policy")).toHaveText("Explicit times only");
  await expect(page.getByText("range: first to last record (export coverage unknown)")).toBeVisible();
  await expect(page.getByTestId("selection-label")).toHaveText("All dated records in the range");
  await shot(page, "timeline-loaded");

  // A click on a bar narrows the records to that bucket; its count matches.
  const counts = (await bars(page).evaluateAll((els) => els.map((x) => Number(x.getAttribute("data-count"))))) as number[];
  expect(counts.length).toBeGreaterThan(1);
  await bars(page).nth(0).click();
  await expect(bars(page).nth(0)).toHaveAttribute("aria-pressed", "true");
  await expect(recordsCount(page)).toHaveText(plural(counts[0]!));
  await expect(page).toHaveURL(/b=2026-03-01T00:00:00Z~2026-03-02T00:00:00Z/);
  await expect(page.getByTestId("records").locator("[data-record]")).toHaveCount(counts[0]!);
  await shot(page, "timeline-bar-drilldown", page.getByTestId("timeline"));

  // Keyboard brush: Shift+ArrowRight extends the selection; Escape clears it.
  await bars(page).nth(0).focus();
  await page.keyboard.press("Shift+ArrowRight");
  await expect(bars(page).nth(1)).toBeFocused();
  await expect(recordsCount(page)).toHaveText(plural(counts[0]! + counts[1]!));
  await expect(page.getByText("2 buckets selected")).toBeVisible();
  // The brushed run becomes the shared date range.
  await page.getByRole("button", { name: "Use as date range" }).click();
  await expect(page).toHaveURL(/from=2026-03-01&to=2026-03-02/);
  await expect(page.getByTestId("scope-bar").getByLabel("From", { exact: true })).toHaveValue("2026-03-01");
  await bars(page).nth(0).focus();
  await page.keyboard.press("Enter");
  await expect(bars(page).nth(0)).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("selection-label")).toHaveText("All dated records in the range");

  // A heatmap cell lists exactly its records; the list view shows the same cells.
  const cell = page.locator("[data-cell]").filter({ hasText: /\d/ }).first();
  const n = Number(await cell.textContent());
  await cell.click();
  await expect(recordsCount(page)).toHaveText(plural(n));
  await expect(page).toHaveURL(/cell=\d\.\d+/);
  await shot(page, "timeline-heatmap-drilldown", page.getByTestId("heatmap"));
  await cell.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.locator("[data-cell]:focus")).toHaveCount(1);
  await page.getByRole("group", { name: "Heatmap view" }).getByRole("button", { name: "List" }).click();
  await expect(page.getByRole("table", { name: "Activity by weekday and hour" })).toContainText("not declared");
  await page.getByRole("group", { name: "Heatmap view" }).getByRole("button", { name: "Grid" }).click();

  // The undated records are their own list below the dated one, outside every range; the
  // status line jumps to it.
  await page.getByRole("button", { name: /undated records: list them/ }).click();
  await expect(page.getByTestId("undated-count")).toHaveText(plural(2));
  await expect(page.getByTestId("undated-records")).toContainText("cannot apply to these records");
  // A row is the shared selection: it opens in the inspector (metadata only).
  await page.getByTestId("undated-records").locator('[data-record="E2:5"]').click();
  await expect(page).toHaveURL(/m=E2\.[0-9a-f]{32}\.5/);
  await expect(page.getByTestId("timeline-selected")).toContainText(/no time in the source|time unreadable/);
  await expect(page.getByTestId("evidence-text")).toHaveCount(0);

  // A record opens in Evidence (selected, text not fetched), then the audited view.
  await page.getByRole("button", { name: "Open E2 row 5 in Evidence" }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.locator('[data-ref="E2:5"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await expect(page.getByTestId("evidence-text")).toHaveCount(0);
  await page.getByTestId("evidence-detail").getByRole("button", { name: "Open message" }).click();
  await expect(page.getByTestId("evidence-text")).toBeVisible();
  const history = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/history`)).json();
  const views = (history.events as Record<string, unknown>[]).filter((x) => x.event === "content_viewed");
  expect(views).toHaveLength(1);
  expect(views[0]).toMatchObject({ file_id: "E2", row_index: 5 });

  // Back returns to the Timeline with the same selection.
  await page.goBack();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("undated-count")).toHaveText(plural(2));
  await expect(page.locator('[data-record="E2:5"]')).toHaveAttribute("aria-current", "true");
});

test("timeline: event comparison with an explicit offset, its windows drill to records; DST needs a choice; latency", async ({
  page,
  request,
}) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#timeline`);
  const ev = page.getByTestId("event-compare");
  await ev.getByLabel("Event (UTC)").fill("2026-03-01T07:42");
  await expect(ev.getByLabel("UTC offset")).toHaveValue("+00:00");
  await ev.getByLabel("Each window").fill("1");
  await ev.getByRole("button", { name: "Compare" }).click();
  await expect(page).toHaveURL(/ev=2026-03-01T07:42:00\+00:00&dur=3600/);
  const windows = ev.getByRole("table", { name: "Windows before and after the event" });
  await expect(windows).toContainText("Before", { timeout: 30_000 });
  await expect(ev).toContainText("Count difference (after − before)");
  await expect(ev).toContainText("does not show that the event caused it");
  const after = windows.getByRole("button", { name: /records after the event: list them/ });
  const nAfter = Number(await after.textContent());
  await after.click();
  await expect(recordsCount(page)).toHaveText(plural(nAfter));
  await shot(page, "timeline-event-comparison", page.getByTestId("heatmap"));

  // A repeated hour (New York fall-back) needs an explicit offset before it can run.
  await page.getByTestId("scope-bar").getByLabel("Display time zone").selectOption("America/New_York");
  await ev.getByLabel("Event (America/New York)").fill("2025-11-02T01:30");
  await expect(ev.getByLabel("UTC offset")).toHaveValue("");
  await expect(ev.getByText("Repeated hour in America/New York")).toBeVisible();
  await ev.getByRole("button", { name: "Compare" }).click();
  await expect(ev.getByRole("alert")).toContainText("occurs twice");
  await ev.getByLabel("UTC offset").selectOption("-05:00");
  await ev.getByRole("button", { name: "Compare" }).click();
  await expect(page).toHaveURL(/ev=2025-11-02T01:30:00-05:00/);

  // Turn latency per conversation: the rules, and each transition's records.
  const lat = page.getByTestId("latency");
  await expect(lat.getByRole("table", { name: "Turn latency per conversation" })).toBeVisible();
  await expect(lat).toContainText("withheld");
  await lat.getByRole("button", { name: "Show transitions" }).first().click();
  const t = page.getByRole("table", { name: "Transitions" });
  await expect(t).toBeVisible();
  await shot(page, "timeline-latency-transitions", page.getByTestId("latency"));
  await t.getByRole("button", { name: /^row \d+$/ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.locator('[data-ref][aria-selected="true"]')).toHaveCount(1, { timeout: 30_000 });
});

test("timeline: stale snapshot, a late response is ignored, error and empty states", async ({ page, request }) => {
  const empty = await makeCase(request, [], "Empty (synthetic)");
  await page.goto(`/case/${empty}#timeline`);
  await expect(page.locator('[data-state="empty"]')).toContainText("Add one to see its timeline.");
  await shot(page, "timeline-empty");

  const caseId = await makeCase(request, ["E1", "E2"]);
  // A slow day-bucket answer must not overwrite the hour buckets asked for after it.
  const timelineRoute = (u: URL) => u.pathname.endsWith("/timeline");
  await page.route(timelineRoute, async (route) => {
    if (route.request().url().includes("granularity=day")) await new Promise((r) => setTimeout(r, 2500));
    await route.continue();
  });
  await page.goto(`/case/${caseId}#timeline`);
  await page.getByRole("group", { name: "Bucket size" }).getByRole("button", { name: "Hour" }).click();
  await expect(bars(page).first()).toHaveAttribute("aria-label", /\d{2}:\d{2}/, { timeout: 30_000 });
  await page.waitForTimeout(3000);
  await expect(bars(page).first()).toHaveAttribute("aria-label", /\d{2}:\d{2}/);
  await expect(page.getByRole("group", { name: "Bucket size" }).getByRole("button", { name: "Hour" })).toHaveAttribute("aria-pressed", "true");
  await page.unroute(timelineRoute);

  // The case changes elsewhere: the next read is refused (409) and shown as stale.
  await addExhibit(request, caseId, "other");
  await page.getByRole("group", { name: "Bucket size" }).getByRole("button", { name: "Day" }).click();
  const stale = page.getByTestId("timeline").locator('[data-state="stale"]');
  await expect(stale).toContainText("The exhibits changed since this timeline was read.");
  await shot(page, "timeline-stale");
  await stale.getByRole("button", { name: "Read the current exhibits" }).click();
  await expect(bars(page).first()).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("scope-bar").getByRole("checkbox", { name: /^E3 / })).toBeVisible();

  // A failing heatmap read is an error with a retry, the rest still works.
  const heatRoute = (u: URL) => u.pathname.endsWith("/timeline/heatmap");
  await page.route(heatRoute, (route) =>
    route.fulfill({ status: 500, json: { code: "internal_error", message: "Synthetic failure.", request_id: "req-test" } }),
  );
  await page.reload();
  const hm = page.getByTestId("heatmap").locator('[data-state="error"]');
  await expect(hm).toContainText("The heatmap could not be read.");
  await expect(hm).toContainText("request ID: req-test");
  await expect(bars(page).first()).toBeVisible();
  await shot(page, "timeline-error", page.getByTestId("heatmap"));
  await page.unroute(heatRoute);
  await hm.getByRole("button", { name: "Try again" }).click();
  await expect(page.locator("[data-cell]").first()).toBeVisible({ timeout: 30_000 });
});
