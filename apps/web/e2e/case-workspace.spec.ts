// The case workspace's shared scope against the REAL API (scripts/e2e_live_api.py), on the
// synthetic Harbour Dispatch exhibits: one sidebar scope for every module, kept in the URL, so
// moving between modules keeps it, Back returns to the previous view and a reload restores it.
import { expect, test } from "@playwright/test";
import { makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

test("workspace: one scope across modules, kept in the URL; Back, reload, keyboard, collapse", async ({ page, request }) => {
  const caseId = await makeCase(request, ["E1", "E2"]);
  await page.goto(`/case/${caseId}#timeline`);
  const side = page.getByTestId("scope-bar");
  await expect(side.getByRole("checkbox", { name: /^E2 / })).toBeVisible({ timeout: 30_000 });

  // The scope: one exhibit, two days, a display zone, assumed times counted.
  // Everything is included (every row ticked) until narrowed: untick all, then tick E1.
  await expect(side.getByRole("checkbox", { name: /^E2 / })).toBeChecked();
  await side.getByRole("checkbox", { name: "All exhibits" }).uncheck();
  await expect(side.getByRole("checkbox", { name: /^E2 / })).not.toBeChecked();
  await side.getByRole("group", { name: "Exhibits" }).getByRole("checkbox", { name: /^E1 / }).check();
  await expect(side.getByRole("checkbox", { name: "All exhibits" })).toHaveAttribute("aria-checked", "mixed");
  await side.getByLabel("From", { exact: true }).fill("2026-03-01");
  await side.getByLabel("To", { exact: true }).fill("2026-03-02");
  await side.getByLabel("Display time zone").selectOption("Europe/London");
  await side.getByRole("button", { name: "Explicit + assumed" }).click();
  const scoped = /f=E1&from=2026-03-01&to=2026-03-02&tz=Europe\/London&tp=all/;
  await expect(page).toHaveURL(new RegExp(`#timeline\\?${scoped.source}`));
  // Only E1's accounts are listed now; the same label in E2 is another account.
  await expect(side.getByRole("checkbox", { name: "harbour-desk in E1" })).toBeVisible();
  await expect(side.getByRole("checkbox", { name: "harbour-desk in E2" })).toHaveCount(0);
  await expect(page.getByTestId("timeline").getByTestId("policy")).toHaveText("Explicit + assumed times");

  // Every module reads the same scope.
  for (const [name, hash] of [
    ["Communications", "communications"],
    ["Content reuse", "reuse"],
    ["Writing characteristics", "writing"],
    ["Style change", "style"],
    ["Evidence", "evidence"],
  ] as const) {
    await tab(page, name).click();
    await expect(page).toHaveURL(new RegExp(`#${hash}\\?${scoped.source}`));
    await expect(side.getByRole("group", { name: "Exhibits" }).getByRole("checkbox", { name: /^E1 / })).toBeChecked();
    await expect(side.getByLabel("Display time zone")).toHaveValue("Europe/London");
  }
  // Evidence lists E1 only, in the display zone.
  await expect(page.locator("[data-ref]").first()).toBeVisible({ timeout: 30_000 });
  await expect(page.locator('[data-ref^="E2:"]')).toHaveCount(0);
  await expect(page.getByText("times in Europe/London")).toBeVisible();

  // Section navigation by keyboard: arrows move between modules, Enter opens, and the scope stays.
  // Evidence lists its views (Conversations, Media, Files, Locations, Mail and containers) before
  // Timeline.
  await tab(page, "Evidence").focus();
  for (let i = 0; i < 6; i++) await page.keyboard.press("ArrowDown");
  await expect(tab(page, "Timeline")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(tab(page, "Timeline")).toHaveAttribute("aria-current", "page");
  await expect(page).toHaveURL(new RegExp(`#timeline\\?${scoped.source}`));

  // Back returns to the previous module with the same scope; Forward again.
  await page.goBack();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await page.goBack();
  await expect(tab(page, "Style change")).toHaveAttribute("aria-current", "page");
  await page.goForward();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");

  // A reload restores tab and scope.
  await page.reload();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(side.getByLabel("From", { exact: true })).toHaveValue("2026-03-01");
  await expect(side.getByRole("button", { name: "Explicit + assumed" })).toHaveAttribute("aria-pressed", "true");

  // The sidebar folds away and comes back; its scope is untouched.
  await side.getByRole("button", { name: "Hide" }).click();
  await expect(page.getByTestId("scope-bar")).toHaveCount(0);
  await shot(page, "workspace-scope-collapsed");
  await page.getByRole("complementary", { name: "Scope" }).getByRole("button", { name: /Scope/ }).click();
  await expect(page.getByTestId("scope-bar").getByLabel("To", { exact: true })).toHaveValue("2026-03-02");

  // "All exhibits" clears the exhibit filter for every module.
  await page.getByRole("checkbox", { name: "All exhibits" }).check();
  await expect(page).not.toHaveURL(/f=E1/);
  // No message text or label in the URL.
  expect(decodeURIComponent(page.url())).not.toMatch(/harbour-desk|Dispatch/);
});
