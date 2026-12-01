import { expect, test, type Page } from "@playwright/test";

const badge = (page: Page) => page.getByRole("note", { name: "Demo fixture notice" });

test("demo flow: inputs -> speakers -> report -> delete", async ({ page }) => {
  await page.goto("/classic");
  await expect(badge(page)).toHaveCount(0);
  await page.getByRole("link", { name: /Try demo mode/ }).click();

  await expect(page).toHaveURL(/\/demo\/compare$/);
  await expect(badge(page)).toBeVisible();
  const proceed = page.getByRole("button", { name: "Continue to speaker selection" });
  await expect(proceed).toBeDisabled();

  await page.getByRole("button", { name: /Load: Synthetic pair: TXT vs multi-speaker JSON/ }).click();
  await expect(proceed).toBeDisabled();
  // Keyboard-operable consent checkbox.
  await page.getByLabel(/I have the right and permission/).focus();
  await page.keyboard.press("Space");
  await expect(proceed).toBeEnabled();
  await proceed.click();

  await expect(page.getByRole("heading", { name: /Choose one speaker per collection/ })).toBeVisible();
  await expect(badge(page)).toBeVisible();
  await expect(page.getByRole("region", { name: "Collection A speakers" })).toContainText('Single speaker "synthetic_a"');
  // Collection B is multi-speaker JSON: a speaker must be chosen explicitly.
  const start = page.getByRole("button", { name: "Start comparison" });
  await expect(start).toBeDisabled();
  await page.getByLabel("Speaker to compare in collection B (required)").selectOption("synthetic_b");
  await expect(start).toBeEnabled();
  await start.click();

  await expect(page).toHaveURL(/\/demo\/compare\/report\//);
  await expect(badge(page)).toBeVisible();
  const decision = page.getByTestId("decision");
  await expect(decision).toContainText("Inconclusive");
  await expect(decision).toContainText("DEMO FIXTURE");
  await expect(page.getByTestId("calibrated-score")).toContainText("Unavailable");
  await expect(page.getByRole("cell", { name: "uncalibrated similarity (not a probability)" })).toBeVisible();
  await expect(page.getByText("demo fixture value, not a result", { exact: true })).toBeVisible();
  // Optional quality stats: present ones shown, missing ones say "unavailable" (never invented).
  const qa = page.getByRole("region", { name: "Collection A" });
  await expect(qa.getByText("Unique words")).toBeVisible();
  await expect(qa.locator("dt:has-text('Conversations') + dd")).toHaveText("unavailable");
  await expect(qa.locator("dt:has-text('Time span') + dd")).toHaveText("6 min");
  await expect(page.getByRole("heading", { name: "Limitations" })).toBeVisible();

  await page.getByRole("button", { name: "Delete report" }).click();
  await page.getByRole("button", { name: "Yes, delete permanently" }).click();
  await expect(page.getByRole("status")).toContainText("Report deleted");
  await expect(badge(page)).toBeVisible();
});

test("demo flow: insufficient input is inconclusive", async ({ page }) => {
  await page.goto("/demo/compare");
  await page.getByRole("button", { name: /Load: Synthetic pair: too little text/ }).click();
  await page.getByLabel(/I have the right and permission/).check();
  await page.getByRole("button", { name: "Continue to speaker selection" }).click();
  await page.getByRole("button", { name: "Start comparison" }).click();
  await expect(page.getByTestId("decision")).toContainText("Inconclusive");
  await expect(page.getByRole("region", { name: "Decision" })).toContainText("Insufficient input");
  await expect(page.getByRole("cell", { name: "unavailable", exact: true }).first()).toBeVisible();
  await expect(page.getByRole("region", { name: "Collection B" })).toContainText("Insufficient input");
  // Warning codes are mapped to readable text.
  await expect(page.getByRole("region", { name: "Collection B" })).toContainText(
    "Very few messages: the style estimate is uncertain.",
  );
});

test("live compare page has no demo badge and no fixture data", async ({ page }) => {
  await page.goto("/compare");
  await expect(badge(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Load:/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Continue to speaker selection" })).toBeDisabled();
});
