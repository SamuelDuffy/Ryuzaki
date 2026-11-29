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

// Add files: each file goes to /v1/parse-preview; the card shows the API's counts, never text.
test("workspace mock: added files become cards from the preview API", async ({ page }) => {
  await page.route("**/v1/parse-preview", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        format: "whatsapp",
        parser_version: "test",
        sha256: "ab".repeat(32),
        n_bytes: 2048,
        n_messages: 30,
        n_unparsed_lines: 1,
        excluded_reason_counts: { media_placeholder: 2 },
        speakers: [
          { speaker: "Ana Vale", n_messages: 22, n_tokens: 300, first_message_utc: "2021-01-01T09:00:00Z", last_message_utc: "2021-02-01T09:00:00Z" },
          { speaker: "Ben Ruiz", n_messages: 8, n_tokens: 90, first_message_utc: "2021-01-02T09:00:00Z", last_message_utc: "2021-01-20T09:00:00Z" },
        ],
        warnings: [],
      }),
    });
  });
  await page.goto("/mock/workspace");
  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  const detail = page.locator("#file-detail");
  await expect(detail).toContainText("WhatsApp export");
  await expect(detail).toContainText("guessed from the format");
  await expect(detail).toContainText("2 accounts, 30 messages, 1 Jan 2021 to 1 Feb 2021");
  await expect(detail).toContainText("abab abab abab abab");
  await expect(page.getByRole("button", { name: "Use Ana Vale as known writing" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Use Ben Ruiz as known writing" })).toBeDisabled();
});
