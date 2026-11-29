import { expect, test } from "@playwright/test";

// Case workspace mock (synthetic data): the pre-comparison checks follow the deployed size rules.
test("workspace mock: opens empty, checks gate Compare, follows the size rules", async ({ page }) => {
  await page.goto("/mock/workspace");
  await expect(page.getByText("Synthetic demo case")).toBeVisible();
  const compare = page.getByRole("button", { name: "Compare", exact: true });

  // Never pre-paired: both sides start empty and Compare explains why it is blocked.
  await expect(compare).toBeDisabled();
  await expect(page.getByText("Choose both sides to compare.")).toBeVisible();

  // Email questioned vs chat known: register mismatch, with a pointer to fix it.
  await page.getByRole("button", { name: /osei-sent\.mbox/ }).click();
  await page.getByRole("button", { name: "Use kofi.osei@example.org as questioned writing" }).click();
  await page.getByRole("button", { name: /harbor-crew\.json/ }).click();
  await page.getByRole("button", { name: "Use wrenfield as known writing" }).click();
  await expect(page.getByText(/Different kinds of writing/)).toBeVisible();
  await expect(compare).toBeDisabled();

  // Chat vs chat with 100+ known and 10+ questioned: large-sample calibration, Compare enabled.
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  await expect(page.getByText(/large-sample chat calibration/)).toBeVisible();
  await expect(compare).toBeEnabled();

  // Picking the known account as questioned moves it instead of duplicating it.
  await page.getByRole("button", { name: "Use wrenfield as questioned writing" }).click();
  await expect(page.getByRole("button", { name: "Use wrenfield as known writing" })).toHaveAttribute("aria-pressed", "false");
  await expect(compare).toBeDisabled();

  // An account under 10 messages can't be the known side.
  await expect(page.getByRole("button", { name: "Use pip as known writing" })).toBeDisabled();

  // Files that can't be compared say why.
  await page.getByRole("button", { name: /statement-draft\.docx/ }).click();
  await expect(page.getByText("Can’t be compared", { exact: true })).toBeVisible();
});
