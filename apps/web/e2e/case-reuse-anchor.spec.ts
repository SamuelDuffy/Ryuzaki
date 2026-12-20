// "Find matches for this message" and the in-memory last result, against the REAL API on the
// synthetic Harbour Dispatch exhibits (E1 row 4 and E2 row 0 are the one exact pair). The search
// is anchored from the Evidence tab and from a pair; returning to the Reuse tab shows the kept
// answer at once, with when it was computed and "Run again". No message text is fetched.
import { expect, test, type Request } from "@playwright/test";
import { makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

test("reuse: anchored search from Evidence and from a pair, instant return to the tab, run again", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  const searches: URL[] = [];
  const views: string[] = [];
  page.on("request", (r: Request) => {
    const u = new URL(r.url());
    if (u.pathname.endsWith("/reuse")) searches.push(u);
    if (u.pathname.endsWith("/message-view")) views.push(u.pathname);
  });

  // Evidence: choose E1 row 4, then "Find matches for this message".
  await page.goto(`/case/${caseId}#evidence`);
  const row = page.locator('[data-ref="E1:4"]');
  await row.click({ timeout: 30_000 });
  await expect(row).toHaveAttribute("aria-selected", "true");
  await shot(page, "reuse-find-matches-from-evidence", page.getByTestId("evidence-detail"));
  await page.getByTestId("evidence-detail").getByRole("button", { name: "Find matches for this message" }).click();
  await expect(tab(page, "Content reuse")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(/rr=1&ra=E1\.4/);
  const panel = page.getByTestId("reuse");
  await expect(panel.getByTestId("reuse-anchor")).toContainText("Matches for one message: E1 row 4");
  const pairs = panel.getByRole("table", { name: "Reuse pairs" });
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 30_000 });
  await expect(pairs.getByRole("button", { name: "Compare E1 row 4 with E2 row 0" })).toBeVisible();
  await expect(panel).toContainText("Algorithmic candidate");
  await expect(panel.getByTestId("reuse-computed")).toContainText(/Computed .+ for this snapshot/);
  expect(searches).toHaveLength(1);
  expect(searches[0]!.searchParams.get("anchor_file_id")).toBe("E1");
  expect(searches[0]!.searchParams.get("anchor_row_index")).toBe("4");
  await shot(page, "reuse-anchored-result");

  // Leave for Evidence and come back: the kept answer is shown at once, without a new search.
  await tab(page, "Evidence").click();
  await expect(page.locator('[data-ref="E1:4"]')).toHaveAttribute("aria-selected", "true", { timeout: 30_000 });
  await tab(page, "Content reuse").click();
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 2_000 });
  await expect(panel.locator('[data-state="loading"]')).toHaveCount(0);
  await expect(panel.getByTestId("reuse-computed")).toContainText(/Computed .+ for this snapshot/);
  expect(searches).toHaveLength(1);

  // "Run again" searches once more and replaces the kept answer.
  await panel.getByTestId("reuse-computed").getByRole("button", { name: "Run again" }).click();
  await expect.poll(() => searches.length).toBe(2);
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 30_000 });
  await expect(panel.getByTestId("reuse-computed").getByRole("button", { name: "Run again" })).toBeEnabled();

  // From a pair: anchor on its other message (E2 row 0), then back to the whole scope.
  await pairs.getByRole("button", { name: "Compare E1 row 4 with E2 row 0" }).click();
  const drawer = page.getByTestId("reuse-pair");
  await drawer.getByRole("button", { name: "Find matches for this message" }).nth(1).click();
  await expect(page).toHaveURL(/ra=E2\.0/);
  await expect(page.getByTestId("reuse-pair")).toHaveCount(0);
  await expect(panel.getByTestId("reuse-anchor")).toContainText("E2 row 0");
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 30_000 });
  expect(searches.at(-1)!.searchParams.get("anchor_file_id")).toBe("E2");
  await panel.getByTestId("reuse-anchor").getByRole("button", { name: "Search the whole scope" }).click();
  await expect(page).not.toHaveURL(/ra=/);
  await expect(panel.getByTestId("reuse-anchor")).toHaveCount(0);
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 30_000 });
  expect(searches.at(-1)!.searchParams.has("anchor_file_id")).toBe(false);

  // Back returns to the E2 anchor from memory: no new search.
  const n = searches.length;
  await page.goBack();
  await expect(panel.getByTestId("reuse-anchor")).toContainText("E2 row 0");
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 2_000 });
  expect(searches).toHaveLength(n);

  // A reload forgets the kept answers (memory only) and searches again.
  await page.reload();
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 30_000 });
  expect(searches).toHaveLength(n + 1);
  // Nothing here opened a message's text.
  expect(views).toHaveLength(0);
});

// Regression (reuse-anchor-flake): Back to an anchor whose search is still on its way must wait
// for that search, not send the same one again. The E2 search is held until after Back, so the
// order is fixed rather than left to the API's speed.
test("reuse: Back to an anchor whose search is still running does not search again", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  const searches: URL[] = [];
  page.on("request", (r: Request) => {
    const u = new URL(r.url());
    if (u.pathname.endsWith("/reuse")) searches.push(u);
  });
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  await page.route(/\/reuse\?.*anchor_file_id=E2/, async (route) => {
    await gate;
    await route.continue();
  });

  await page.goto(`/case/${caseId}#reuse?rr=1&ra=E1.4`);
  const panel = page.getByTestId("reuse");
  const pairs = panel.getByRole("table", { name: "Reuse pairs" });
  await expect(pairs.locator("[data-pair]")).toHaveCount(1, { timeout: 30_000 });
  await pairs.getByRole("button", { name: "Compare E1 row 4 with E2 row 0" }).click();
  await page.getByTestId("reuse-pair").getByRole("button", { name: "Find matches for this message" }).nth(1).click();
  await expect(page).toHaveURL(/ra=E2\.0/);
  await expect.poll(() => searches.length).toBe(2);
  // Leave the E2 anchor before its answer arrives, then come back to it.
  await panel.getByTestId("reuse-anchor").getByRole("button", { name: "Search the whole scope" }).click();
  await expect(page).not.toHaveURL(/ra=/);
  await expect.poll(() => searches.length).toBe(3);
  await page.goBack();
  await expect(panel.getByTestId("reuse-anchor")).toContainText("E2 row 0");
  release();
  await expect(panel.getByTestId("reuse-computed")).toContainText(/Computed .+ for this snapshot/, { timeout: 30_000 });
  await expect(pairs.getByRole("button", { name: "Compare E1 row 4 with E2 row 0" })).toBeVisible();
  expect(searches).toHaveLength(3);
  expect(searches.filter((u) => u.searchParams.get("anchor_file_id") === "E2")).toHaveLength(1);
});
