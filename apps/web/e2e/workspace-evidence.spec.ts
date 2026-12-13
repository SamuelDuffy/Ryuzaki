import { expect, test, type Page, type Route } from "@playwright/test";

// T07: evidence-quality checks of the chosen pair in the workspace review, before Compare, against
// mocked /v1 routes. Issues that need review must be ticked; the review goes with the comparison;
// two sides that are largely the same text can't be compared. All names and numbers are synthetic.

type Seen = { path: string; body: string };

function gateVerdict(n: number) {
  return { status: "detected", writing_register: "sms", supported: true, reason: null, gate_score: 0.9, gate_score_semantics: "uncalibrated_classifier_output", n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" };
}

const SPEAKERS: Record<string, { speaker: string; n_messages: number }[]> = {
  "known-a.txt": [{ speaker: "Ana Vale", n_messages: 40 }],
  "questioned.txt": [{ speaker: "M", n_messages: 30 }],
};

const SIDE = { n_messages: 30, n_words: 360, n_dated: 30, n_unparsed_lines: 0, n_bad_timestamps: 0, n_repeated: 0, quality_warnings: [], sufficient: true };
const LIMITS = "These checks find shared, repeated, thin or undated material in the two sides. They do not detect machine-generated text or deliberate imitation of someone's style, and passing them is no evidence against either.";
const SHA = "e".repeat(64);

const issue = (code: string, severity: string, effect: string, message: string) => ({
  code, severity, effect, side: "across", counts: {}, message, effect_text: `Effect of ${code}.`,
});
const COPIED = issue("copied_text", "review", "may_inflate_similarity", "3 questioned messages of 6 or more words repeat a known message word for word; 1 questioned message shares a passage of 8 or more consecutive words with the known side.");
const PARTIAL = { ...issue("dates_partial", "info", "conditions_unknown", "10 of the questioned side's 30 usable messages have no readable date; the time between the sides is measured on the rest."), side: "questioned" };
const IDENTICAL = issue("identical_evidence", "review", "not_comparable", "30 of 30 questioned messages of 3 or more words also appear on the known side.");

const checks = (issues: unknown[], status: string) => ({
  checks_version: "evidence-checks-v1", checks_sha256: SHA, params: {}, status, known: SIDE, questioned: SIDE, issues, limits: LIMITS,
});

async function mockApi(page: Page, evidence: { status: number; body: unknown }): Promise<Seen[]> {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route: Route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const body = req.postData() ?? "";
    seen.push({ path, body });
    const ok = (data: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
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
      const name = Object.keys(SPEAKERS).find((n) => body.includes(`filename="${n}"`)) ?? "";
      const sp = SPEAKERS[name]!;
      const n = sp.reduce((a, s) => a + s.n_messages, 0);
      return ok({ format: "whatsapp", parser_version: "t", sha256: "cd".repeat(32), n_bytes: 900, n_messages: n, n_unparsed_lines: 0, excluded_reason_counts: {}, speakers: sp.map((s) => ({ ...s, n_tokens: 100, register_check: gateVerdict(s.n_messages) })), register_check: gateVerdict(n), warnings: [] });
    }
    if (path === "/v1/evidence-checks") return ok(evidence.body, evidence.status);
    if (path === "/v1/comparisons")
      return ok({ job_id: "job-ev", status: "COMPLETED", stages_completed: [], model_profile: "luar", model_version: "x", created_at: "2026-11-29T00:00:00Z", expires_at: "2026-11-29T01:00:00Z", warnings: [] }, 201);
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

async function setUp(page: Page, evidence: { status: number; body: unknown }) {
  const seen = await mockApi(page, evidence);
  await page.goto("/workspace");
  await expect(page.getByText(/Rules from the deployed profile \(profile-luar-test\)/)).toBeVisible();
  for (const [name, id] of [["known-a.txt", "E7"], ["questioned.txt", "E8"]] as const) {
    await page.locator('input[type="file"]').setInputFiles({ name, mimeType: "text/plain", buffer: Buffer.from(`synthetic ${name}`) });
    await expect(page.getByText(`Added ${id}.`)).toBeVisible();
  }
  await page.getByRole("button", { name: /^E7/ }).click();
  await page.getByRole("button", { name: "Use Ana Vale as known writing" }).click();
  await page.getByRole("button", { name: /^E8/ }).click();
  await page.getByRole("button", { name: "Use M as questioned writing" }).click();
  return seen;
}

const field = (body: string, name: string) => body.match(new RegExp(`name="${name}"\\r?\\n\\r?\\n(.*)\\r?\\n`))?.[1];

test("issues that need review hold Compare until reviewed, and the review goes with the comparison", async ({ page }) => {
  const seen = await setUp(page, { status: 200, body: checks([COPIED, PARTIAL], "review") });
  const box = page.getByTestId("evidence-checks");
  await expect(box.getByTestId("evidence-copied_text")).toContainText("repeat a known message word for word");
  await expect(box.getByTestId("evidence-dates_partial")).toContainText("have no readable date");
  await expect(box).toContainText("do not detect machine-generated text or deliberate imitation");
  if (process.env.T07_SHOTS) await page.getByRole("region", { name: "The question" }).screenshot({ path: `${process.env.T07_SHOTS}/evidence-review.png` });
  // The checks read exactly the pair Compare would send.
  const sent = seen.find((r) => r.path === "/v1/evidence-checks")?.body ?? "";
  expect(field(sent, "speaker_a")).toBe("Ana Vale");
  expect(field(sent, "speaker_b")).toBe("M");

  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await expect(compare).toBeDisabled();
  await expect(page.getByText("Review the evidence checks above to compare.")).toBeVisible();
  await box.getByText("How this affects the result").first().click();
  await expect(box).toContainText("Effect of copied_text.");
  await box.getByRole("checkbox", { name: "I have reviewed these evidence issues" }).check();
  await expect(compare).toBeEnabled();
  await compare.click();
  await expect(page).toHaveURL(/\/report\/job-ev/);
  const body = seen.find((r) => r.path === "/v1/comparisons")?.body ?? "";
  expect(JSON.parse(field(body, "evidence_review") ?? "null")).toEqual({ checks_sha256: SHA, reviewed: ["copied_text", "dates_partial"] });
});

test("identical evidence turns Compare off for the pair", async ({ page }) => {
  await setUp(page, { status: 200, body: checks([IDENTICAL], "review") });
  await expect(page.getByTestId("evidence-identical_evidence")).toContainText("30 of 30 questioned messages");
  await expect(page.getByRole("alert").filter({ hasText: "largely the same text" })).toBeVisible();
  await expect(page.getByRole("checkbox", { name: "I have reviewed these evidence issues" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
});

test("clear checks need no review and the checks shown still go with the comparison", async ({ page }) => {
  const seen = await setUp(page, { status: 200, body: checks([], "clear") });
  await expect(page.getByTestId("evidence-checks")).toContainText("no shared, repeated, thin or undated material found");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-ev/);
  const body = seen.find((r) => r.path === "/v1/comparisons")?.body ?? "";
  expect(JSON.parse(field(body, "evidence_review") ?? "null")).toEqual({ checks_sha256: SHA, reviewed: [] });
});

test("checks that could not run don't block Compare and send no review", async ({ page }) => {
  const seen = await setUp(page, { status: 500, body: { code: "internal_error", message: "x" } });
  await expect(page.getByTestId("evidence-checks")).toContainText("Evidence checks could not run here");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-ev/);
  const body = seen.find((r) => r.path === "/v1/comparisons")?.body ?? "";
  expect(body).not.toContain("evidence_review");
});
