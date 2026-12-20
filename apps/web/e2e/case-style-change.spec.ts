// The Style change module (experimental, claim off) against the REAL API on the synthetic
// Harbour stream (tests/fixtures/synthetic_only/harbour_stream): it is labelled experimental, the
// abstention and its reason come first, windows are keyboard-operable and open their source rows
// in the audited Evidence view. Validation, stale, error and empty states.
import { expect, test } from "@playwright/test";
import { STREAM, accountRefs, addExhibit, makeCase, shot, tab } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const wall = (iso: string) => iso.slice(0, 16);

test("style change: experimental scan abstains with its reason; windows open source rows; stale and error", async ({ page, request }) => {
  const empty = await makeCase(request, [], "Empty (synthetic)");
  await page.goto(`/case/${empty}#style`);
  await expect(page.locator('[data-state="empty"]')).toHaveText("No exhibits yet. Add one to scan an account.");
  await shot(page, "style-change-empty");

  const caseId = await makeCase(request, ["E3"], "Harbour stream (synthetic)");
  const refs = await accountRefs(request, caseId);
  await page.goto(`/case/${caseId}#style`);
  const panel = page.getByTestId("style-change");
  await expect(panel.getByTestId("experimental-note")).toContainText("Experimental");
  await expect(panel.getByTestId("experimental-note")).toContainText("cannot support a finding");

  // Validation: the reference end must sit inside the scan range.
  const form = panel.getByRole("form", { name: "Scan selection" });
  await expect(form.getByLabel("Account").locator("option", { hasText: "harbour-desk (E1)" })).toHaveCount(1, { timeout: 30_000 });
  await form.getByLabel("Account").selectOption(refs["E1:harbour-desk"]!);
  await form.getByLabel("Scan from (UTC)").fill(wall(STREAM.start));
  await form.getByLabel("Reference ends").fill(wall(STREAM.start));
  await form.getByLabel("Scan to").fill(wall(STREAM.end));
  await form.getByRole("button", { name: "Run scan" }).click();
  await expect(form.getByRole("alert")).toContainText("must be before");

  await form.getByLabel("Reference ends").fill(wall(STREAM.reference_end));
  await form.getByRole("button", { name: "Run scan" }).click();
  await expect(page).toHaveURL(/sa=[0-9a-f]{32}&ss=2026-03-03T06:00:00Z&sr=2026-03-05T08:08:00Z&se=2026-03-09T13:24:00Z/);

  // The outcome is an abstention, with its reason, before anything else.
  const outcome = panel.getByTestId("style-outcome");
  await expect(outcome).toHaveAttribute("data-outcome", "abstain", { timeout: 60_000 });
  await expect(outcome).toContainText("No result: the scan abstained");
  await expect(outcome).toContainText("No calibrated null population");
  await expect(panel.getByRole("list", { name: "What the scan used" })).toContainText(`${STREAM.n_account_messages}Account messages`);
  await shot(page, "style-change-loaded");

  // Windows by keyboard: focus one, Enter selects it and shows its source rows.
  const win = panel.locator('[data-window="3"]');
  await win.focus();
  await page.keyboard.press("Enter");
  await expect(win).toHaveAttribute("aria-pressed", "true");
  // The window opens in the inspector (beside the module, not inside it).
  const detail = page.getByTestId("window-detail");
  await expect(detail).toContainText("3 · reference");
  await shot(page, "style-change-window", page.getByTestId("style-outcome"));
  await detail.getByRole("button", { name: /^first: E1 row \d+$/ }).click();
  await expect(tab(page, "Evidence")).toHaveAttribute("aria-current", "page");
  await expect(page.locator('[data-ref][aria-selected="true"]')).toHaveCount(1, { timeout: 30_000 });
  await page.goBack();
  await expect(page.getByTestId("window-detail")).toContainText("3 · reference");

  // The case changes elsewhere: a re-run on the pinned snapshot is refused and shown as stale.
  await addExhibit(request, caseId, "other");
  await page.getByTestId("style-change").getByLabel("Scan to").fill("2026-03-09T13:00");
  await page.getByTestId("style-change").getByRole("button", { name: "Run scan" }).click();
  const stale = page.getByTestId("style-change").locator('[data-state="stale"]');
  await expect(stale).toContainText("The exhibits changed");
  await stale.getByRole("button", { name: "Read the current exhibits" }).click();
  await expect(page.getByTestId("style-outcome")).toHaveAttribute("data-outcome", "abstain", { timeout: 60_000 });

  // A failing scan is an error with a retry.
  const sc = (u: URL) => u.pathname.endsWith("/style-change");
  await page.route(sc, (route) =>
    route.fulfill({ status: 500, json: { code: "internal_error", message: "Synthetic failure.", request_id: "req-test" } }),
  );
  await page.reload();
  const err = page.getByTestId("style-change").locator('[data-state="error"]');
  await expect(err).toContainText("The style-change scan could not be read.");
  await shot(page, "style-change-error");
  await page.unroute(sc);
});
