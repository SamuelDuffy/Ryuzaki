// ER05: method-failure retrieval against the live API, which serves the synthetic fixture corpus
// (tests/fixtures/synthetic_only/failure_corpus, wired in scripts/e2e_live_api.py).
import { expect, test } from "@playwright/test";

test("a seeded condition finds the independent replication, labels reused data, drops irrelevant", async ({ page }) => {
  await page.goto("/research");
  // The page link in the workbench (the Settings navigation lists it too).
  await page.locator("#main").getByRole("link", { name: "Method failures" }).click();
  await expect(page.getByRole("heading", { name: /Method failures/ })).toBeVisible();
  await expect(page.getByText("EXPERIMENTAL")).toBeVisible();
  await expect(page.getByTestId("corpus-line")).toContainText("synthetic fixture");
  await expect(page.getByTestId("corpus-line")).toContainText("1 withheld");

  await page.getByLabel("message length").selectOption("short");
  await page.getByLabel("topic control").selectOption("same_topic");

  await expect(page.getByTestId("result-count")).toContainText("3 of 4 records match");
  await expect(page.getByTestId("independence-syn-f-002")).toHaveText("Independent replication");
  await expect(page.getByTestId("independence-syn-f-003")).toHaveText("Reuses the original data");
  await expect(page.getByTestId("failure-syn-f-004")).toHaveCount(0);
  await expect(page.getByTestId("result-count")).toContainText("1 excluded: recorded under a different condition");
  await expect(page.getByTestId("failure-syn-f-005")).toHaveCount(0);

  await page.getByLabel("Independent replication").check();
  await expect(page.getByTestId("result-count")).toContainText("1 of 4 records match");
  await expect(page.getByTestId("failure-syn-f-002")).toBeVisible();
  await expect(page.getByTestId("failure-syn-f-003")).toHaveCount(0);
});

test("every result resolves to its source passage", async ({ page }) => {
  await page.goto("/research/failures");
  await page.getByTestId("failure-syn-f-003").getByRole("button", { name: /source passage/ }).click();
  const detail = page.getByTestId("failure-detail");
  await expect(detail).toContainText("Gamma reanalysis");
  await expect(detail).toContainText("Section 3");
  await expect(detail).toContainText("re-ran the analysis on the released Alpha posts");
});
