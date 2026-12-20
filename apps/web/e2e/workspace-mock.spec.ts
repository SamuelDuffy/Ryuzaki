import { expect, test } from "@playwright/test";

// Case workspace mock (synthetic data): the pre-comparison checks follow the deployed size rules.
test("workspace mock: opens empty, checks gate Compare, follows the size rules", async ({ page }) => {
  await page.goto("/workspace");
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
  await expect(page.getByText(/enough for the large-sample calibration/)).toBeVisible();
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

test("workspace mock: Swap exchanges the sides, Clear empties both, the status says so", async ({ page }) => {
  await page.goto("/workspace");
  const swap = page.getByRole("button", { name: "Swap" });
  const clear = page.getByRole("button", { name: "Clear" });
  await expect(swap).toBeDisabled();
  await expect(clear).toBeDisabled();
  await page.getByRole("button", { name: /harbor-crew\.json/ }).click();
  await page.getByRole("button", { name: "Use wrenfield as known writing" }).click();
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  const question = page.getByRole("region", { name: "The question" });
  await expect(question.locator("p").first()).toContainText(/k_osei.*wrenfield/);
  await swap.click();
  await expect(page.getByText("Swapped the questioned and known writing.")).toBeVisible();
  await expect(question.locator("p").first()).toContainText(/wrenfield.*k_osei/);
  await expect(page.getByRole("button", { name: "Use k_osei as known writing" })).toHaveAttribute("aria-pressed", "true");
  await clear.click();
  await expect(page.getByText("Both sides cleared.")).toBeVisible();
  await expect(page.getByText("Choose both sides to compare.")).toBeVisible();
  await expect(swap).toBeDisabled();
});

test("workspace mock: the file filters keep a visible file selected", async ({ page }) => {
  await page.goto("/workspace");
  const filters = page.getByRole("group", { name: "Show files" });
  await expect(filters.getByRole("button", { name: "All 6" })).toHaveAttribute("aria-pressed", "true");
  await filters.getByRole("button", { name: "Needs attention 2" }).click();
  const tiles = page.locator('button[aria-controls="file-detail"]');
  // The selected file (E1, usable) is hidden, so the first file needing attention is selected.
  await expect(page.locator("#detail-title")).toHaveText("statement-draft.docx");
  await expect(tiles).toHaveCount(2);
  await filters.getByRole("button", { name: "Usable 4" }).click();
  await expect(tiles).toHaveCount(4);
  await expect(page.locator("#detail-title")).toHaveText("harbor-crew.json");
});

/** A RegisterVerdict as POST /v1/parse-preview returns it (null register = too few messages). */
function gateVerdict(register: string | null, n: number, supported = true) {
  return register
    ? { status: "detected", writing_register: register, supported, reason: null, gate_score: 0.9, gate_score_semantics: "uncalibrated_classifier_output", n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" }
    : { status: "unknown", writing_register: null, supported: null, reason: "too_few_messages", gate_score: null, gate_score_semantics: null, n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" };
}

// The kind of writing comes from the register gate, not the format, when the gate gives one.
test("workspace mock: an added file's kind of writing comes from the register gate", async ({ page }) => {
  await page.route("**/v1/parse-preview", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        format: "whatsapp", // the format alone would say text messages
        parser_version: "test",
        sha256: "ef".repeat(32),
        n_bytes: 1024,
        n_messages: 40,
        n_unparsed_lines: 0,
        excluded_reason_counts: {},
        speakers: [{ speaker: "Cy Moss", n_messages: 40, n_tokens: 400, register_check: gateVerdict("irc", 40) }],
        register_check: gateVerdict("irc", 40),
        warnings: [],
      }),
    }),
  );
  await page.goto("/workspace");
  await page.locator('input[type="file"]').setInputFiles({ name: "crew.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  const detail = page.locator("#file-detail");
  await expect(detail).toContainText("WhatsApp export");
  await expect(detail).toContainText("Chat (read from the writing itself)");
  await expect(detail).not.toContainText("guessed from the format");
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
        register_check: gateVerdict(null, 3),
        warnings: [],
      }),
    });
  });
  await page.goto("/workspace");
  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  const detail = page.locator("#file-detail");
  await expect(detail).toContainText("WhatsApp export");
  await expect(detail).toContainText("guessed from the format; too few messages to read the writing itself (3 of at least 5)");
  await expect(detail).toContainText("2 accounts, 30 messages, 1 Jan 2021 to 1 Feb 2021");
  await expect(detail).toContainText("abab abab abab abab");
  await expect(page.getByRole("button", { name: "Use Ana Vale as known writing" })).toBeEnabled();
  await expect(page.getByRole("button", { name: "Use Ben Ruiz as known writing" })).toBeDisabled();
});


// End to end: rules from the profile, two uploads, Compare sends both files and opens the report.
test("workspace: compare two uploaded files with the calibrated profile", async ({ page }) => {
  const seen: { path: string; body: string }[] = [];
  const speakers: Record<string, { speaker: string; n_messages: number }[]> = {
    "dee-texts.txt": [{ speaker: "Dee", n_messages: 40 }],
    "unknown-sender.txt": [{ speaker: "M", n_messages: 12 }],
  };
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const body = req.postData() ?? "";
    seen.push({ path, body });
    const ok = (data: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    if (path === "/v1/models")
      return ok({ models: [{ model_profile: "luar", model_version: "profile-luar:profile-luar-test:luar@x", is_mock: false, description: "", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null }] });
    if (path === "/v1/models/luar/rules")
      return ok({
        model_profile: "luar",
        model_version: "profile-luar:profile-luar-test:luar@x",
        registers: { sms: { calibration_population: "synthetic sms", min_known: 10, min_questioned: 5, max_known_used: 50, max_questioned_used: 50, bands: [] } },
        unsupported_registers: ["essay"],
      });
    if (path === "/v1/parse-preview") {
      const name = Object.keys(speakers).find((n) => body.includes(n)) ?? "";
      return ok({ format: "whatsapp", parser_version: "t", sha256: "cd".repeat(32), n_bytes: 900, n_messages: 40, n_unparsed_lines: 0, excluded_reason_counts: {}, speakers: speakers[name]!.map((s) => ({ ...s, n_tokens: 100, register_check: gateVerdict("sms", s.n_messages) })), register_check: gateVerdict("sms", 40), warnings: [] });
    }
    if (path === "/v1/comparisons")
      return ok({ job_id: "job-ws", status: "COMPLETED", stages_completed: [], model_profile: "luar", model_version: "x", created_at: "2026-11-29T00:00:00Z", expires_at: "2026-11-29T01:00:00Z", warnings: [] }, 201);
    return route.fulfill({ status: 404, body: "{}" });
  });
  await page.goto("/workspace");
  await expect(page.getByText(/Rules from the deployed profile \(profile-luar-test\)/)).toBeVisible();
  const input = page.locator('input[type="file"]');
  await input.setInputFiles({ name: "dee-texts.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  await page.getByRole("button", { name: "Use Dee as known writing" }).click();
  await input.setInputFiles({ name: "unknown-sender.txt", mimeType: "text/plain", buffer: Buffer.from("y") });
  await expect(page.getByText("Added E8.")).toBeVisible();
  await page.getByRole("button", { name: "Use M as questioned writing" }).click();
  await expect(page.getByText("Questioned side: 12 messages; all 12 are used.")).toBeVisible();
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-ws\?known=E7&questioned=E8$/);
  const create = seen.find((r) => r.path === "/v1/comparisons");
  expect(create?.body).toMatch(/name="model_profile"\r?\n\r?\nluar/);
  expect(create?.body).toMatch(/name="speaker_a"\r?\n\r?\nDee/);
  expect(create?.body).toMatch(/name="speaker_b"\r?\n\r?\nM\r?\n/);
  expect(create?.body).toContain('filename="dee-texts.txt"');
});

// F9: the workspace is the main screen; old mock links redirect; the classic flow stays reachable.
test("the case workspace is the main screen and old links still work", async ({ page }) => {
  await page.goto("/workspace");
  await expect(page.getByText("Synthetic demo case")).toBeVisible();
  await page.goto("/mock/workspace");
  await expect(page).toHaveURL(/\/workspace$/);
  await page.goto("/mock/workspace/report/job-1?known=E1&questioned=E2");
  await expect(page).toHaveURL(/\/report\/job-1\?known=E1&questioned=E2$/);
  // One global bar on every page: a named navigation landmark (review 2026-12-01; case-first
  // redesign: Cases, Processing, Settings).
  await page.goto("/about");
  const nav = page.getByRole("banner").getByRole("navigation", { name: "Global" });
  await expect(nav.getByRole("link")).toHaveText(["Cases", "Processing", "Settings"]);
  await expect(nav.getByRole("link", { name: "Cases", exact: true })).toHaveAttribute("href", "/");
  await expect(nav.getByRole("link", { name: "Settings", exact: true })).toHaveAttribute("aria-current", "page");
});
