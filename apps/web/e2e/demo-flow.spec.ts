import { expect, test, type Page } from "@playwright/test";

const badge = (page: Page) => page.getByRole("note", { name: "Demo fixture notice" });

test("demo flow: inputs -> preflight -> report -> delete", async ({ page }) => {
  await page.goto("/");
  await expect(badge(page)).toHaveCount(0);
  await page.getByRole("link", { name: /Try demo mode/ }).click();

  await expect(page).toHaveURL(/\/demo\/compare$/);
  await expect(badge(page)).toBeVisible();
  const proceed = page.getByRole("button", { name: "Continue to quality check" });
  await expect(proceed).toBeDisabled();

  await page.getByRole("button", { name: /Load: Synthetic pair: TXT vs multi-speaker JSON/ }).click();
  // Collection B is multi-speaker JSON: a speaker must be chosen explicitly.
  await expect(proceed).toBeDisabled();
  await page.getByLabel("Speaker to compare in collection B (required)").selectOption("synthetic_b");
  // Keyboard-operable consent checkbox.
  await page.getByLabel(/I have the right and permission/).focus();
  await page.keyboard.press("Space");
  await expect(proceed).toBeEnabled();
  await proceed.click();

  await expect(page.getByRole("heading", { name: /Quality check before analysis/ })).toBeVisible();
  await expect(badge(page)).toBeVisible();
  await expect(page.getByRole("region", { name: /Collection B — speaker synthetic_b/ })).toContainText("Sufficient input");
  await page.getByRole("button", { name: "Start comparison" }).click();

  await expect(page).toHaveURL(/\/demo\/compare\/report\//);
  await expect(badge(page)).toBeVisible();
  const decision = page.getByTestId("decision");
  await expect(decision).toContainText("Inconclusive");
  await expect(decision).toContainText("DEMO FIXTURE");
  await expect(page.getByTestId("calibrated-score")).toContainText("Unavailable");
  await expect(page.getByRole("cell", { name: "uncalibrated similarity (not a probability)" })).toBeVisible();
  await expect(page.getByText("demo fixture value, not a result", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Limitations" })).toBeVisible();

  await page.getByRole("button", { name: "Delete uploads and report" }).click();
  await page.getByRole("button", { name: "Yes, delete permanently" }).click();
  await expect(page.getByRole("status")).toContainText("Uploads and report deleted");
  await expect(badge(page)).toBeVisible();
});

test("demo flow: insufficient input is inconclusive", async ({ page }) => {
  await page.goto("/demo/compare");
  await page.getByRole("button", { name: /Load: Synthetic pair: too little text/ }).click();
  await page.getByLabel(/I have the right and permission/).check();
  await page.getByRole("button", { name: "Continue to quality check" }).click();
  await expect(page.getByText(/At least one collection is insufficient/)).toBeVisible();
  await page.getByRole("button", { name: "Start comparison" }).click();
  await expect(page.getByTestId("decision")).toContainText("Inconclusive");
  await expect(page.getByRole("region", { name: "Decision" })).toContainText("Insufficient input");
  await expect(page.getByRole("cell", { name: "unavailable", exact: true }).first()).toBeVisible();
});

test("live compare page has no demo badge and no fixture data", async ({ page }) => {
  await page.goto("/compare");
  await expect(badge(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Load:/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Continue to quality check" })).toBeDisabled();
});
