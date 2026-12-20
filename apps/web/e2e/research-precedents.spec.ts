// ER01 precedent explorer, against the REAL API (scripts/e2e_live_api.py) serving the invented
// collection tests/fixtures/synthetic_only/precedents_fictional: three decisions that may be
// bundled and one whose manifest forbids redistribution.
import { expect, test } from "@playwright/test";

test("filters return only the matching decision; the citation opens its exact paragraph", async ({ page }) => {
  await page.goto("/research");
  // The page link in the workbench (the Settings navigation lists it too).
  await page.locator("#main").getByRole("link", { name: "Precedents" }).click();
  await expect(page.getByRole("heading", { name: "Precedents", level: 1 })).toBeVisible();
  await expect(page.getByText("does not predict admissibility")).toBeVisible();

  await page.getByRole("searchbox").fill("reliability");
  await page.getByLabel("Jurisdiction").selectOption("Fictland");
  await page.getByLabel("Decided from").fill("2024-01-01");
  await page.getByLabel("Decided to").fill("2024-12-31");
  await page.getByRole("button", { name: "Search" }).click();

  await expect(page.getByTestId("result-count")).toHaveText("1 passage in 1 decision.");
  await expect(page.getByTestId("hit-fict-2024-fhc-31")).toHaveCount(1);
  await expect(page.getByTestId(/hit-fict-2020|hit-fict-2024-nca/)).toHaveCount(0);

  await page.getByRole("link", { name: "[2024] FHC 31 at [3]" }).click();
  await expect(page).toHaveURL(/decision=fict-2024-fhc-31&para=3/);
  const target = page.getByTestId("para-3");
  await expect(target).toHaveAttribute("aria-current", "location");
  await expect(target).toContainText("On reliability, the Court held");
  await expect(target).toBeInViewport();
  await expect(page.getByTestId("para-2")).not.toHaveAttribute("aria-current", "location");
  await expect(page.getByTestId("decision")).toContainText("originals/fict-2024-fhc-31.txt");
});

test("a decision without redistribution permission is excluded and unsearchable", async ({ page }) => {
  await page.goto("/research/precedents?q=kestrelplum");
  await expect(page.getByTestId("result-count")).toHaveText("0 passages in 0 decisions.");
  const excluded = page.getByTestId("excluded");
  await expect(excluded).toContainText("[2024] FHC 55");
  await expect(excluded).toContainText("Redistribution rights not verified");
  await page.goto("/research/precedents?decision=fict-2024-fhc-55-not-permitted");
  await expect(page.getByText("That decision is not in the collection.")).toBeVisible();
  await expect(page.getByTestId("decision")).toHaveCount(0);
});
