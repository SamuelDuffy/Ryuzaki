// Analysis > Accommodation (ER08, experimental, descriptive) against the REAL API on the synthetic
// mailbox (tests/fixtures/synthetic_only/accommodation/E1-dyads.mbox): the dyads with their
// exclusion rules and coverage, a built dyad's rule trace, windows and Phase 09 values, a window
// message opening in Evidence (Back returns), an excluded dyad's failing rule, the alternatives
// beside every view, and Settings > Methods and validation > Accommodation (ER08).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { FIX, makeCase, shot, tab } from "./caseWorkspace";
import { LIVE_API } from "./liveApi";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const MAILBOX = join(FIX, "accommodation", "E1-dyads.mbox");

test("accommodation: dyads with rules and coverage, windows open their sources, alternatives stated", async ({ page, request }) => {
  const caseId = await makeCase(request, [], "Accommodation (synthetic)");
  const up = await request.post(`${LIVE_API}/v1/cases/${caseId}/files`, {
    multipart: { file: { name: "E1-dyads.mbox", mimeType: "application/mbox", buffer: readFileSync(MAILBOX) } },
  });
  expect(up.status()).toBe(201);

  await page.goto(`/case/${caseId}#accommodation`);
  await expect(tab(page, "Accommodation")).toHaveAttribute("aria-current", "page");
  const view = page.getByTestId("accommodation");
  await expect(view.getByTestId("experimental-note")).toContainText("Experimental");
  await expect(view.getByTestId("experimental-note")).toContainText("no causal, influence, identity");
  const dyads = view.getByRole("table", { name: "Dyads with explicit reply links" });
  await expect(dyads.locator("tbody tr")).toHaveCount(7, { timeout: 60_000 });
  await expect(dyads.locator('tr[data-status="windows_built"]')).toHaveCount(1);
  await expect(view.getByRole("list", { name: "Coverage" })).toContainText("7Dyads considered");
  await expect(view.getByTestId("coverage-exclusions")).toContainText("1 Early and late replies less than 30 days apart");
  await expect(view.getByTestId("alternatives").first()).toContainText("Topic:");
  await expect(view.getByTestId("alternatives").first()).toContainText("Exposure:");

  // Choose the built dyad: the detail and the inspector follow, the URL keeps it.
  const built = dyads.locator('tr[data-status="windows_built"]');
  await built.click();
  await expect(page).toHaveURL(/af=[0-9a-f]{32}&ap=[0-9a-f]{32}/);
  await expect(page.getByTestId("dyad-inspector")).toContainText("4 matched");
  const detail = page.getByTestId("dyad-detail");
  await expect(detail).toHaveAttribute("data-status", "windows_built", { timeout: 60_000 });
  const trace = page.getByRole("table", { name: "Rule trace" });
  await expect(trace.locator('tr[data-state="passed"]')).toHaveCount(5);
  const msgs = page.getByRole("table", { name: "Window messages (each opens in Evidence)" });
  await expect(msgs.locator("tbody tr")).toHaveCount(12);
  await expect(msgs).toContainText("Third-party control");
  const features = page.getByRole("table", { name: /Writing features per window and role/ });
  await expect(features).toContainText("needs a declared language");
  await view.getByLabel("Language").selectOption("en");
  await expect(page).toHaveURL(/al=en/);
  await expect(features).not.toContainText("needs a declared language", { timeout: 60_000 });
  await expect(page.getByTestId("alternatives")).toHaveCount(2);
  await shot(page, "accommodation-windows", detail);

  // A window message opens in Evidence (the audited view); Back returns to the dyad.
  await msgs.getByRole("button", { name: /^Open E1 row \d+ in Evidence$/ }).first().click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.locator('[data-ref][aria-selected="true"]')).toHaveCount(1, { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("dyad-detail")).toHaveAttribute("data-status", "windows_built", { timeout: 60_000 });

  // An excluded dyad names its rule and builds no window.
  await dyads.locator("tbody tr", { hasText: "less than 30 days" }).click();
  await expect(page.getByTestId("dyad-detail")).toHaveAttribute("data-status", "excluded", { timeout: 60_000 });
  await expect(page.locator('[data-state="excluded"]')).toContainText("Early and late replies less than 30 days apart");
  await expect(trace.locator('tr[data-rule="minimum_gap"]')).toHaveAttribute("data-state", "failed");
  await expect(trace.locator('tr[data-rule="distinct_texts"]')).toHaveAttribute("data-state", "not_reached");
  await expect(page.getByRole("table", { name: "Window messages (each opens in Evidence)" })).toHaveCount(0);
  await shot(page, "accommodation-excluded", page.getByTestId("dyad-detail"));
});

test("Methods and validation: the ER08 pilot view says it is unavailable without Codex's results file", async ({ page }) => {
  // The live API reads experiments/forensic_research/accommodation/results.json, which is not in
  // this repository: the page names the file it looked for and shows no number.
  await page.goto("/research/accommodation");
  const view = page.getByTestId("accommodation-research");
  await expect(view.getByRole("heading", { name: "Accommodation (ER08)" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Accommodation (ER08)" })).toBeVisible();
  await expect(view).toContainText("lead/lag placebo", { timeout: 30_000 });
  await expect(view).toContainText("Topic:");
  await expect(view.locator('[data-state="unavailable"]')).toContainText("Pilot results unavailable");
  await expect(view.getByRole("table")).toHaveCount(0);
  await shot(page, "accommodation-research-unavailable");
});

test("Methods and validation: the ER08 pilot view shows what the results file says (synthetic answer)", async ({ page, request }) => {
  // The API's answer shape with SYNTHETIC values (not the pilot's): the page shows them as given.
  const live = await (await request.get(`${LIVE_API}/v1/research/accommodation`)).json();
  const results = {
    archive_rows: 101,
    candidate_dyads: 11,
    four_replies_and_minimum_gap: 7,
    disjoint_dyads: 3,
    status: "exploratory",
    median_gap_days: 41.5,
    measures: { all: { mean_contrast: 0.25, bootstrap_ci95: [-0.5, 0.75], two_sided_time_shuffle_tail: 0.5 } },
  };
  const body = {
    ...live,
    status: "ok",
    reason: null,
    source: "results.json",
    source_sha256: "ab".repeat(32),
    results,
    rows: [{ view: "all", definition: "Pronouns, initial capitals, terminal exclamation, log length", ...results.measures.all }],
  };
  await page.route(`${LIVE_API}/v1/research/accommodation`, (r) => r.fulfill({ json: body }));
  await page.goto("/research/accommodation");
  const view = page.getByTestId("accommodation-research");
  const table = view.getByRole("table", { name: "Partner-vs-control change by feature view" });
  await expect(table).toContainText("+0.2500");
  await expect(table).toContainText("[−0.5000, +0.7500]");
  await expect(view).toContainText("3 of 7");
  await expect(view).toContainText("lead/lag placebo");
});
