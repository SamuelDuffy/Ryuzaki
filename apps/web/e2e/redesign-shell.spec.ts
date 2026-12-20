// Case-first redesign: the app shell, the legacy route handling, the shared case scope across
// sections, reload and Back, the Overview inspector and the shortcut overlay, against the REAL API
// (LIVE_API, scripts/e2e_live_api.py) on the synthetic Harbour Dispatch exhibits.
import { expect, test, type Page } from "@playwright/test";
import { makeCase, tab } from "./caseWorkspace";
import { LIVE_API } from "./liveApi";

const HEX = "0123456789abcdef0123456789abcdef";
let caseId = "";

test.beforeAll(async ({ request }) => {
  caseId = await makeCase(request, ["E1", "E2"], "Shell walkthrough (synthetic)");
});

const nav = (page: Page) => page.getByRole("navigation", { name: "Case sections" });
const global = (page: Page) => page.getByRole("navigation", { name: "Global" });

test("Cases is the landing route; Processing and Settings are global destinations", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1, name: "Cases" })).toBeVisible();
  await expect(global(page).getByRole("link", { name: "Cases" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByTestId("cases-table").getByRole("link", { name: "Shell walkthrough (synthetic)" }).first()).toBeVisible({ timeout: 30_000 });
  // Compare and Cross-compare are not global destinations any more.
  await expect(global(page).getByRole("link", { name: /compare/i })).toHaveCount(0);
  await global(page).getByRole("link", { name: "Processing" }).click();
  await expect(page).toHaveURL(/\/lab$/);
  await global(page).getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Preferences" })).toBeVisible();
  await page.goto("/research");
  await expect(global(page).getByRole("link", { name: "Settings" })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("navigation", { name: "Settings" }).getByRole("link", { name: "Methods and validation" })).toHaveAttribute("aria-current", "page");
});

test("legacy bench links open the case's Compare with their inputs; a bad case opens Cases", async ({ page }) => {
  await page.goto(`/?case=${caseId}&spec=${HEX}&junk=1`);
  await expect(page).toHaveURL(`/case/${caseId}/compare?spec=${HEX}`);
  await expect(nav(page)).toBeVisible();
  await expect(tab(page, "Compare")).toHaveAttribute("aria-current", "page");

  await page.goto(`/?case=${caseId}&pair=${HEX}.0.1`);
  await expect(page).toHaveURL(`/case/${caseId}/compare?pair=${HEX}.0.1`);

  await page.goto(`/?case=${caseId}&q=${encodeURIComponent("E1:harbour-desk")}&k=${encodeURIComponent("E2:pilot")}`);
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}/compare\\?q=E1%3Aharbour-desk&k=E2%3Apilot$`));

  // An encoded case id (a copied link) is decoded once.
  await page.goto(`/?case=${encodeURIComponent(encodeURIComponent(caseId))}`);
  await expect(page).toHaveURL(`/case/${caseId}/compare`);

  await page.goto("/?case=not-a-case");
  await expect(page).toHaveURL("/?notice=invalid-case");
  await expect(page.getByTestId("legacy-notice")).toContainText("Choose a case to continue.");
});

test("legacy Cross-compare and Cases links", async ({ page }) => {
  await page.goto(`/search?case=${caseId}`);
  await expect(page).toHaveURL(`/case/${caseId}/cross-compare`);
  await expect(tab(page, "Cross-compare")).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("heading", { name: "Cross-compare" })).toBeVisible();

  await page.goto("/search");
  await expect(page).toHaveURL("/?intent=cross-compare");
  await expect(page.getByTestId("legacy-notice")).toContainText("Choose a case to open Cross-compare");
  await expect(page.getByTestId("cases-table").getByRole("link", { name: "Shell walkthrough (synthetic)" }).first()).toHaveAttribute("href", /\/cross-compare$/, { timeout: 30_000 });

  await page.goto("/case");
  await expect(page).toHaveURL("/");
});

test("old case hashes open their new sections with the scope kept", async ({ page }) => {
  const cases: [string, string, string][] = [
    ["overview", "Overview", "Overview"],
    ["evidence?f=E1", "Evidence", "Evidence"],
    ["timeline?f=E1", "Timeline", "Timeline"],
    ["communications", "Communications", "Connections"],
    ["reuse", "Content reuse", "Analysis"],
    ["writing", "Writing characteristics", "Analysis"],
    ["style", "Style change", "Analysis"],
  ];
  for (const [hash, label, section] of cases) {
    await page.goto(`/case/${caseId}#${hash}`);
    await expect(tab(page, label)).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
    await expect(page.getByTestId("module-crumbs")).toContainText(section);
    await expect(page).toHaveURL(new RegExp(`#${hash.replace("?", "\\?")}$`));
  }
});

test("scope and selection survive sections, reload and Back; Reset clears the scope", async ({ page }) => {
  await page.goto(`/case/${caseId}#evidence?f=E1`);
  await expect(page.getByTestId("active-scope")).toContainText("Exhibit E1", { timeout: 30_000 });
  await tab(page, "Timeline").click();
  await expect(page).toHaveURL(/#timeline\?f=E1$/);
  await expect(page.getByTestId("active-scope")).toContainText("Exhibit E1");
  await tab(page, "Hypotheses").click();
  await expect(page).toHaveURL(/#hypotheses\?f=E1$/);
  // A module that cannot apply a scope field names it.
  await expect(page.getByTestId("scope-not-applied")).toContainText("exhibits");
  await page.reload();
  await expect(tab(page, "Hypotheses")).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
  await expect(page.getByTestId("active-scope")).toContainText("Exhibit E1");
  await page.goBack();
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  // A full-page mode keeps the shell; going back to a section keeps the scope.
  await tab(page, "Compare").click();
  await expect(page).toHaveURL(`/case/${caseId}/compare`);
  await expect(page.getByTestId("active-scope")).toContainText("Exhibit E1");
  await tab(page, "Evidence").click();
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}#evidence\\?f=E1$`));
  await page.getByRole("button", { name: "Reset scope" }).click();
  await expect(page.getByTestId("active-scope")).toHaveCount(0);
  await expect(page).toHaveURL(new RegExp(`/case/${caseId}#evidence$`));
});

test("Overview: exhibits open in the inspector with a reference; focus returns on close", async ({ page }) => {
  await page.goto(`/case/${caseId}`);
  const table = page.getByTestId("overview-exhibits");
  const row = table.locator("tbody tr").first();
  await expect(row).toContainText("E1", { timeout: 30_000 });
  await row.click();
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.getByRole("heading", { name: "Exhibit E1" })).toBeVisible();
  await expect(inspector.getByRole("button", { name: /Copy reference/ })).toBeVisible();
  await expect(inspector.getByRole("link", { name: "Open original" })).toHaveAttribute("href", new RegExp(`/case/${caseId}#evidence\\?f=E1$`));
  // Keyboard: Down moves to the next exhibit, the inspector follows; Escape-free close returns focus.
  await row.focus();
  await page.keyboard.press("ArrowDown");
  await expect(inspector.getByRole("heading", { name: "Exhibit E2" })).toBeVisible();
  await inspector.getByRole("button", { name: "Close inspector" }).click();
  await expect(inspector).toBeHidden();
  await expect(table.locator("tbody tr").nth(1)).toBeFocused();
  // Times carry their zone.
  await expect(page.getByRole("region", { name: "Case brief" })).toContainText("UTC");
});

test("shortcut overlay, section shortcuts and the Analysis index from the registry", async ({ page }) => {
  await page.goto(`/case/${caseId}`);
  await expect(page.getByTestId("case-overview")).toBeVisible({ timeout: 30_000 });
  await page.keyboard.press("?");
  const dialog = page.getByRole("dialog", { name: "Keyboard shortcuts" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("region", { name: "Case sections" })).toContainText("Go to Evidence");
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await page.keyboard.press("g");
  await page.keyboard.press("a");
  await expect(tab(page, "Analysis")).toHaveAttribute("aria-current", "page");
  const index = page.getByTestId("analysis-index");
  await expect(index.getByRole("row", { name: /Style change/ })).toContainText("Experimental");
  await expect(index.getByRole("row", { name: /Writing characteristics/ })).toContainText("Descriptive");
  await expect(page.locator('[data-experimental="true"]').first()).toContainText("EXPERIMENTAL", { ignoreCase: true });
});

test("every listed module opens a working destination", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.goto(`/case/${caseId}`);
  await expect(tab(page, "Overview")).toHaveAttribute("aria-current", "page", { timeout: 30_000 });
  const links = await nav(page).getByRole("link").all();
  const names = await Promise.all(links.map((l) => l.textContent()));
  expect(names.length).toBeGreaterThan(15);
  for (const name of names) {
    await tab(page, (name ?? "").trim()).click();
    await expect(page.locator("#main")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByTestId("case-error")).toHaveCount(0);
  }
  expect(errors).toEqual([]);
  void LIVE_API;
});
