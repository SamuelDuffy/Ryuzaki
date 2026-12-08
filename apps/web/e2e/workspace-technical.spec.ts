import { expect, test, type Page, type Route } from "@playwright/test";

// W6: "technical email" is declared per comparison (the register gate never detects it), shown
// only when both sides are email and the deployed profile has that calibration, and sent as
// writing_register. Mocked /v1 routes; all names, files and numbers are synthetic.

const SHOTS = process.env.W6_SHOTS;

type Seen = { method: string; path: string; body: string };

function gateVerdict(n: number) {
  return { status: "detected", writing_register: "email", supported: true, reason: null, gate_score: 0.9, gate_score_semantics: "uncalibrated_classifier_output", n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" };
}

const SPEAKERS: Record<string, { speaker: string; n_messages: number }[]> = {
  "known-list.mbox": [{ speaker: "dev.one@example.org", n_messages: 40 }],
  "questioned-list.mbox": [
    { speaker: "anon@example.net", n_messages: 12 },
    { speaker: "few@example.net", n_messages: 7 },
  ],
};

const RULE = (population: string, minQ: number) => ({ calibration_population: population, min_known: 10, min_questioned: minQ, max_known_used: 25, max_questioned_used: 25, bands: [] });

async function mockApi(page: Page, withTechnical: boolean): Promise<Seen[]> {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route: Route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const body = req.postData() ?? "";
    seen.push({ method: req.method(), path, body });
    const ok = (data: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    if (path === "/v1/models")
      return ok({ models: [{ model_profile: "luar", model_version: "profile-luar:profile-luar-test:luar@x", is_mock: false, description: "", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null }] });
    if (path === "/v1/models/luar/rules")
      return ok({
        model_profile: "luar",
        model_version: "profile-luar:profile-luar-test:luar@x",
        registers: {
          email: RULE("synthetic business email", 5),
          ...(withTechnical ? { email_technical: RULE("synthetic technical lists", 10) } : {}),
        },
        unsupported_registers: ["essay"],
      });
    if (path === "/v1/parse-preview") {
      const name = Object.keys(SPEAKERS).find((n) => body.includes(`filename="${n}"`)) ?? "";
      const sp = SPEAKERS[name]!;
      const n = sp.reduce((a, s) => a + s.n_messages, 0);
      return ok({ format: "mbox", parser_version: "t", sha256: "ab".repeat(32), n_bytes: 900, n_messages: n, n_unparsed_lines: 0, excluded_reason_counts: {}, speakers: sp.map((s) => ({ ...s, n_tokens: 100, register_check: gateVerdict(s.n_messages) })), register_check: gateVerdict(n), warnings: [] });
    }
    if (path === "/v1/comparisons")
      return ok({ job_id: "job-tech", status: "COMPLETED", stages_completed: [], model_profile: "luar", model_version: "x", created_at: "2026-12-04T00:00:00Z", expires_at: "2026-12-04T01:00:00Z", warnings: [] }, 201);
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

async function addFile(page: Page, name: string, id: string) {
  await page.locator('input[type="file"]').setInputFiles({ name, mimeType: "application/mbox", buffer: Buffer.from(`synthetic ${name}`) });
  await expect(page.getByText(`Added ${id}.`)).toBeVisible();
}

async function setUp(page: Page, withTechnical = true, questioned = "anon@example.net") {
  const seen = await mockApi(page, withTechnical);
  await page.goto("/workspace");
  await expect(page.getByText(/Rules from the deployed profile \(profile-luar-test\)/)).toBeVisible();
  await addFile(page, "known-list.mbox", "E7");
  await addFile(page, "questioned-list.mbox", "E8");
  await page.getByRole("button", { name: /^E7/ }).click();
  await page.getByRole("button", { name: "Use dev.one@example.org as known writing" }).click();
  await page.getByRole("button", { name: /^E8/ }).click();
  await page.getByRole("button", { name: `Use ${questioned} as questioned writing` }).click();
  return seen;
}

const BOX = /Both sides are technical email/;

test("technical email: off by default, opt-in per pair, sent as writing_register", async ({ page }) => {
  const seen = await setUp(page);
  const box = page.getByRole("checkbox", { name: BOX });
  await expect(box).toBeVisible();
  await expect(box).not.toBeChecked();
  await expect(page.getByText("Same kind of writing on both sides: email.")).toBeVisible();
  await box.check();
  await expect(page.getByText("Same kind of writing on both sides: technical email (declared by you).")).toBeVisible();
  await expect(page.getByTestId("declare-technical")).toContainText("at least 10 questioned messages");

  if (SHOTS) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole("region", { name: "The question" }).screenshot({ path: `${SHOTS}/technical-1440.png` });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByTestId("declare-technical").scrollIntoViewIfNeeded();
    await page.getByTestId("declare-technical").screenshot({ path: `${SHOTS}/technical-390.png` });
    await page.setViewportSize({ width: 1280, height: 720 });
  }

  // Another questioned account and back: the declaration does not carry over.
  await page.getByRole("button", { name: "Use few@example.net as questioned writing" }).click();
  await page.getByRole("button", { name: "Use anon@example.net as questioned writing" }).click();
  await expect(page.getByRole("checkbox", { name: BOX })).not.toBeChecked();
  await page.getByRole("checkbox", { name: BOX }).check();

  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-tech/);
  const body = seen.find((r) => r.path === "/v1/comparisons")?.body ?? "";
  expect(body).toMatch(/name="writing_register"\r?\n\r?\nemail_technical/);
});

test("technical email needs 10 questioned messages: 7 is a problem only when declared", async ({ page }) => {
  await setUp(page, true, "few@example.net");
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeEnabled();
  await page.getByRole("checkbox", { name: BOX }).check();
  await expect(page.getByText("Questioned side has 7 messages; at least 10 are needed for a conclusion.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
});

test("without the tick, or without the calibration, no writing_register is sent", async ({ page }) => {
  const seen = await setUp(page, false);
  await expect(page.getByTestId("declare-technical")).toHaveCount(0);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-tech/);
  const body = seen.find((r) => r.path === "/v1/comparisons")?.body ?? "";
  expect(body).not.toContain('name="writing_register"');
});
