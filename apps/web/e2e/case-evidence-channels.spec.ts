// P07 against the REAL API (LIVE_API, scripts/e2e_live_api.py). Research: Settings > Methods and
// validation > Evidence-channel fusion shows the synthetic fixture's numbers exactly as the file
// states them (tests/fixtures/synthetic_only/fusion_benchmark/results.json), the gate "Not met",
// and "Unavailable" when the route says so. Case: Analysis > Evidence channels lists channel
// coverage and each message's channel states (Harbour Dispatch E1 + an mbox), filters, opens a
// row in the inspector with its channel facts, shows two ticked rows side by side, and carries
// no score anywhere on screen.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test } from "@playwright/test";
import { FIX, makeCase, shot, tab } from "./caseWorkspace";
import { LIVE_API } from "./liveApi";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const FILE = JSON.parse(readFileSync(join(FIX, "fusion_benchmark", "results.json"), "utf8")) as {
  status: string;
  train_cal_eval_blocks: number[];
  train_cal_eval_distinct_accounts: number[];
  results: Record<"lexical" | "lexical_fusion", Record<string, number | number[]>>;
};

test("fusion benchmark: every number traces to the file, gate not met, unavailable without it", async ({ page }) => {
  await page.goto("/research");
  await page.locator("#main").getByRole("link", { name: "Evidence-channel fusion" }).click();
  await expect(page.getByRole("heading", { name: "Evidence-channel fusion", level: 1 })).toBeVisible();
  await expect(page.getByTestId("fusion-gate-notice")).toContainText("Release gate not met");
  await expect(page.getByTestId("fusion-source")).toContainText(FILE.status);
  await expect(page.getByTestId("fusion-gate-status")).toHaveText("Not met");

  // Each arm's cells carry the file's exact values.
  for (const arm of ["lexical", "lexical_fusion"] as const) {
    const row = page.getByTestId("fusion-primary").locator(`tr[data-arm="${arm}"]`);
    const raw = FILE.results[arm];
    for (const col of ["cllr", "auc", "coverage", "false_supports", "false_inconsistent"])
      await expect(row.locator(`[data-col="${col}"] [data-raw]`)).toHaveAttribute("data-raw", String(raw[col]));
  }
  const fusion = FILE.results.lexical_fusion;
  const ci = fusion.paired_95_interval as number[];
  const delta = page.getByTestId("fusion-delta");
  await expect(delta.locator("[data-raw]").first()).toHaveAttribute("data-raw", String(fusion.delta_cllr));
  await expect(delta.locator("[data-raw]").nth(1)).toHaveAttribute("data-raw", String(ci[0]));
  await expect(delta.locator("[data-raw]").nth(2)).toHaveAttribute("data-raw", String(ci[1]));
  await expect(page.locator('[data-check="paired_cllr_gain"]')).toHaveAttribute("data-met", "false");
  await expect(page.locator('[data-check="false_supports"]')).toHaveAttribute("data-met", "false");

  // Sample sizes as blocks and accounts; an arm the file lacks is listed as such.
  const parts = page.getByTestId("fusion-partitions");
  await expect(parts.locator('[data-partition="evaluation"] td').first()).toHaveText(String(FILE.train_cal_eval_blocks[2]));
  await expect(parts.locator('[data-partition="evaluation"] td').nth(1)).toHaveText(String(FILE.train_cal_eval_distinct_accounts[2]));
  await expect(page.getByTestId("fusion-controls").locator('tr[data-arm="permuted_metadata"]')).toHaveAttribute("data-in-file", "false");
  await expect(page.getByTestId("fusion-availability")).toContainText("Unavailable");
  await shot(page, "p07-fusion-benchmark");

  // Without the file: unavailable, and no number.
  await page.route(`${LIVE_API}/v1/research/fusion-benchmark`, (route) =>
    route.fulfill({
      json: {
        status: "unavailable",
        reason: "The fusion results file is not on this machine.",
        source_file: "experiments/forensic_research/fusion_wiki/results.json",
        partitions: [],
        arms: [],
        primary_baseline: "lexical",
        primary_candidate: "lexical_fusion",
        gate: { text: "Withheld.", met: false, checks: [] },
      },
    }),
  );
  await page.reload();
  await expect(page.getByTestId("fusion-unavailable")).toContainText("not on this machine");
  await expect(page.getByTestId("fusion-primary")).toHaveCount(0);
});

test("evidence channels: coverage, filter, inspector facts, pair, no score", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "mail"]);
  await page.goto(`/case/${caseId}#channels`);
  await expect(tab(page, "Evidence channels")).toHaveAttribute("aria-current", "page");
  const view = page.getByTestId("evidence-channels");
  await expect(view.getByTestId("channels-not-fused")).toContainText("Not fused");
  const timing = view.locator('[data-channel="timing"]').first();
  await expect(timing).toBeVisible({ timeout: 30_000 });

  // The counts the API states are the counts on screen.
  const api = await request.get(`${LIVE_API}/v1/cases/${caseId}/evidence-channels?limit=1`);
  const payload = (await api.json()).result.payload as { n_messages: number; channels: { channel: string; n_available: number }[] };
  for (const c of payload.channels)
    await expect(view.locator(`tr[data-channel="${c.channel}"]`)).toHaveAttribute("data-available", String(c.n_available));
  await expect(view.locator("tr[data-ref]").first()).toBeVisible();
  await shot(page, "p07-evidence-channels");

  // Messages without media attachments: every listed row lacks that channel.
  await view.getByLabel("Show messages").selectOption("media_attachments.missing");
  await expect(page).toHaveURL(/chf=media_attachments\.missing/);
  await expect(view.getByRole("heading", { name: "Messages without media attachments" })).toBeVisible({ timeout: 30_000 });
  const rows = view.locator("tr[data-ref]");
  for (const v of await rows.evaluateAll((els) => els.map((e) => e.getAttribute("data-available") ?? "")))
    expect(v.split(",")).not.toContain("media_attachments");
  await view.getByLabel("Show messages").selectOption("");

  // A row opens in the shared inspector with its channel facts; reload keeps it.
  await view.locator("tr[data-ref]").first().click();
  await expect(page).toHaveURL(/[#&?]m=E\d/);
  const facts = page.getByTestId("channels-selected");
  await expect(facts).toContainText("How it is known", { timeout: 30_000 });
  await page.reload();
  await expect(page.getByTestId("channels-selected")).toBeVisible({ timeout: 30_000 });
  await shot(page, "p07-evidence-channels-inspector");

  // Two ticked rows, side by side (listed, not compared).
  const boxes = view.locator("tr[data-ref] input[type=checkbox]");
  await boxes.nth(0).check();
  await boxes.nth(1).check();
  await view.getByRole("button", { name: "Show channels side by side" }).click();
  await expect(page.getByTestId("channels-pair").locator("tbody tr")).toHaveCount(4);

  // No score of any kind on the case view.
  const text = (await page.locator("body").innerText()).toLowerCase();
  for (const word of ["likelihood ratio:", "fused score", "threshold:", "probability"]) expect(text).not.toContain(word);
});
