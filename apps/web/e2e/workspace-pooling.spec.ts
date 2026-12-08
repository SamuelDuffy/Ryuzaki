import { expect, test, type Page, type Route } from "@playwright/test";

// F6b: pooling examiner-linked accounts into one side, against mocked /v1 routes. Opt-in per
// comparison, refused when an account would be on both sides, stated on the report. All names,
// files and numbers are synthetic.

const SHOTS = process.env.F6B_SHOTS;

type Seen = { method: string; path: string; body: string };

function gateVerdict(n: number) {
  return { status: "detected", writing_register: "sms", supported: true, reason: null, gate_score: 0.9, gate_score_semantics: "uncalibrated_classifier_output", n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" };
}

const SPEAKERS: Record<string, { speaker: string; n_messages: number }[]> = {
  "known-a.txt": [{ speaker: "Ana Vale", n_messages: 40 }],
  "questioned.txt": [{ speaker: "M", n_messages: 12 }],
  "alias.txt": [
    { speaker: "ana.vale", n_messages: 30 },
    { speaker: "Bo Synth", n_messages: 25 },
  ],
};

async function mockApi(page: Page): Promise<Seen[]> {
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
        registers: { sms: { calibration_population: "synthetic sms", min_known: 10, min_questioned: 5, max_known_used: 50, max_questioned_used: 50, bands: [] } },
        unsupported_registers: ["essay"],
      });
    if (path === "/v1/parse-preview") {
      const name = Object.keys(SPEAKERS).find((n) => body.includes(`filename="${n}"`)) ?? "";
      const sp = SPEAKERS[name]!;
      const n = sp.reduce((a, s) => a + s.n_messages, 0);
      return ok({ format: "whatsapp", parser_version: "t", sha256: "cd".repeat(32), n_bytes: 900, n_messages: n, n_unparsed_lines: 0, excluded_reason_counts: {}, speakers: sp.map((s) => ({ ...s, n_tokens: 100, register_check: gateVerdict(s.n_messages) })), register_check: gateVerdict(n), warnings: [] });
    }
    if (path === "/v1/comparisons")
      return ok({ job_id: "job-pool", status: "COMPLETED", stages_completed: [], model_profile: "luar", model_version: "x", created_at: "2026-11-29T00:00:00Z", expires_at: "2026-11-29T01:00:00Z", warnings: [] }, 201);
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

async function addFile(page: Page, name: string, id: string) {
  await page.locator('input[type="file"]').setInputFiles({ name, mimeType: "text/plain", buffer: Buffer.from(`synthetic ${name}`) });
  await expect(page.getByText(`Added ${id}.`)).toBeVisible();
}

async function linkByHand(page: Page, first: string, second: string) {
  const panel = page.getByRole("region", { name: "Linked accounts" });
  const toggle = panel.getByRole("button", { name: "Linked accounts details" });
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await panel.getByLabel("First account").selectOption({ label: first });
  await panel.getByLabel("Second account").selectOption({ label: second });
  await panel.getByLabel("Based on").selectOption({ label: "Case documents (e.g. subscriber records)" });
  await panel.getByRole("button", { name: "Link as one person" }).click();
  await expect(panel.getByText("Basis: case documents", { exact: true }).first()).toBeVisible();
}

/** Three uploads: E7 known account, E8 questioned account, E9 the known account's alias. */
async function setUp(page: Page) {
  const seen = await mockApi(page);
  await page.goto("/workspace");
  await expect(page.getByText(/Rules from the deployed profile \(profile-luar-test\)/)).toBeVisible();
  await addFile(page, "known-a.txt", "E7");
  await addFile(page, "questioned.txt", "E8");
  await addFile(page, "alias.txt", "E9");
  await page.getByRole("button", { name: /^E7/ }).click();
  await page.getByRole("button", { name: "Use Ana Vale as known writing" }).click();
  await page.getByRole("button", { name: /^E8/ }).click();
  await page.getByRole("button", { name: "Use M as questioned writing" }).click();
  return seen;
}

const KNOWN_BOX = "Known writing: Include linked accounts (your assumption)";

test("include linked accounts: off by default, opt-in, sends the union's files and the link basis", async ({ page }) => {
  const seen = await setUp(page);
  // No links yet: nothing to include.
  await expect(page.getByTestId("pool-known")).toHaveCount(0);
  await linkByHand(page, "Ana Vale (in E7, known-a.txt)", "ana.vale (in E9, alias.txt)");

  const box = page.getByRole("checkbox", { name: KNOWN_BOX });
  await expect(box).toBeVisible();
  await expect(box).not.toBeChecked();
  await expect(page.getByTestId("pool-questioned")).toHaveCount(0);
  const pool = page.getByTestId("pool-known");
  await expect(pool).toContainText("Adds ana.vale in E9 (basis: case documents) to Ana Vale as one sample.");
  await expect(pool).toContainText("Ryuzaki treats them as one person only because you linked them");
  await box.check();
  await expect(page.getByRole("status").filter({ hasText: "Linked accounts will be included in the known writing." })).toBeVisible();
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeEnabled();

  if (SHOTS) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await pool.scrollIntoViewIfNeeded();
    await page.getByRole("region", { name: "The question" }).screenshot({ path: `${SHOTS}/checkbox-1440.png` });
    await page.setViewportSize({ width: 390, height: 844 });
    await pool.scrollIntoViewIfNeeded();
    await pool.screenshot({ path: `${SHOTS}/checkbox-390.png` });
    await page.setViewportSize({ width: 1280, height: 720 });
  }

  // Choosing another account and back turns it off: it is per comparison.
  await page.getByRole("button", { name: /^E9/ }).click();
  await page.getByRole("button", { name: "Use Bo Synth as known writing" }).click();
  await expect(page.getByTestId("pool-known")).toHaveCount(0);
  await page.getByRole("button", { name: /^E7/ }).click();
  await page.getByRole("button", { name: "Use Ana Vale as known writing" }).click();
  await expect(page.getByRole("checkbox", { name: KNOWN_BOX })).not.toBeChecked();
  await page.getByRole("checkbox", { name: KNOWN_BOX }).check();

  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-pool\?known=E7&questioned=E8$/);
  const create = seen.find((r) => r.path === "/v1/comparisons");
  const body = create?.body ?? "";
  expect(body).toMatch(/name="speaker_a"\r?\n\r?\nAna Vale/);
  expect(body).toMatch(/name="pool_files"; filename="alias.txt"/);
  const poolA = body.match(/name="pool_a"\r?\n\r?\n(.*)\r?\n/)?.[1];
  expect(JSON.parse(poolA ?? "null")).toEqual([{ file: 0, speaker: "ana.vale", file_id: "E9", link_basis: "case_documents" }]);
  expect(body).not.toContain('name="pool_b"');
});

test("without the tick, Compare sends one account per side", async ({ page }) => {
  const seen = await setUp(page);
  await linkByHand(page, "Ana Vale (in E7, known-a.txt)", "ana.vale (in E9, alias.txt)");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-pool/);
  const body = seen.find((r) => r.path === "/v1/comparisons")?.body ?? "";
  expect(body).not.toContain("pool_files");
  expect(body).not.toContain("pool_a");
});

test("refused when a linked account is the questioned account; untick to compare", async ({ page }) => {
  await setUp(page);
  await linkByHand(page, "Ana Vale (in E7, known-a.txt)", "M (in E8, questioned.txt)");
  const box = page.getByRole("checkbox", { name: KNOWN_BOX });
  await box.check();
  const alert = page.getByTestId("pool-known").getByRole("alert");
  await expect(alert).toHaveText(
    "Can’t include linked accounts: M (E8) is linked to the known account but is the questioned account. An account can be on one side only. Unlink it or compare without linked accounts.",
  );
  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await expect(compare).toBeDisabled();
  await expect(page.getByText("Fix the linked-accounts problem above, or untick it, to compare.")).toBeVisible();
  // The questioned side is refused the same way.
  await page.getByRole("checkbox", { name: "Questioned writing: Include linked accounts (your assumption)" }).check();
  await expect(page.getByTestId("pool-questioned").getByRole("alert")).toContainText("Ana Vale (E7) is linked to the questioned account but is the known account.");
  await page.getByRole("checkbox", { name: "Questioned writing: Include linked accounts (your assumption)" }).uncheck();
  await box.uncheck();
  await expect(alert).toHaveCount(0);
  await expect(compare).toBeEnabled();
});

test("refused when the same linked account would go into both sides", async ({ page }) => {
  await setUp(page);
  // Bo Synth is linked to both the known and the questioned account.
  await linkByHand(page, "Ana Vale (in E7, known-a.txt)", "Bo Synth (in E9, alias.txt)");
  await linkByHand(page, "M (in E8, questioned.txt)", "Bo Synth (in E9, alias.txt)");
  // Through Bo Synth, M is in the known account's group, so the known side is refused outright.
  await page.getByRole("checkbox", { name: KNOWN_BOX }).check();
  await expect(page.getByTestId("pool-known").getByRole("alert")).toContainText("is the questioned account");
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
});

// The report states the pooled side, lists the accounts and that the link is the examiner's.
test("report: a pooled side is labelled as the examiner's assumption", async ({ page }) => {
  const ev = {
    file_a: {
      sha256: "ab".repeat(32),
      n_bytes: 900,
      format: "whatsapp",
      speaker: "Ana Vale",
      n_messages_used: 70,
      pooled_with: [{ sha256: "ce".repeat(32), n_bytes: 500, format: "whatsapp", speaker: "ana.vale", file_id: "E9", link_basis: "case_documents", n_messages_used: 30, n_duplicates_removed: 12 }],
    },
    file_b: { sha256: "cd".repeat(32), n_bytes: 400, format: "whatsapp", speaker: "M", n_messages_used: 12, pooled_with: [] },
    declared_register: null,
  };
  const quality = { eligible_messages: 70, total_tokens: 700, n_windows: 7, languages: {}, excluded_reason_counts: {}, warnings: [], sufficient: true, n_total_messages: 70, unique_words: null, n_conversations: 1, time_span_seconds: 600 };
  const status = { job_id: "job-pool", status: "INCONCLUSIVE", stages_completed: [], model_profile: "luar", model_version: "profile-luar:profile-luar-test:luar@synthetic", created_at: "2026-11-29T10:00:00Z", expires_at: "2026-11-29T11:00:00Z", warnings: [] };
  await page.route("**/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const ok = (d: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(d) });
    if (path === "/v1/comparisons/job-pool") return ok(status);
    if (path === "/v1/comparisons/job-pool/report")
      return ok({
        job_id: "job-pool",
        status: "INCONCLUSIVE",
        generated_at: "2026-11-29T10:00:00Z",
        deletion_deadline: "2026-11-29T11:00:00Z",
        evidence: ev,
        report_sha256: "ef".repeat(32),
        audit_entry_sha256: "12".repeat(32),
        code_version: "synthetic-code",
        report: {
          schema_version: "1.3",
          decision: "INCONCLUSIVE",
          abstention_reason: "evidence_between_thresholds",
          components: [],
          calibrated_score: null,
          log10_likelihood_ratio: null,
          calibration_population: null,
          quality_a: quality,
          quality_b: { ...quality, eligible_messages: 12, n_total_messages: 12 },
          model_versions: { scorer: "profile-luar:profile-luar-test:luar@synthetic", parser: "parser-synthetic" },
          limitations: [
            "Pooled known side: the messages of 2 accounts the examiner linked as one person were combined into one sample. The link is the examiner's assumption, not something Ryuzaki established; if the accounts are not one person, this result does not hold.",
          ],
        },
      });
    return route.fulfill({ status: 404, body: "{}" });
  });
  await page.goto("/report/job-pool?known=E7&questioned=E8");
  const pooled = page.getByTestId("ws-pooled");
  await expect(pooled).toContainText("Known writing pooled from 2 accounts you linked as one person (your assumption)");
  await expect(pooled).toContainText("Ana Vale: 40 messages (the chosen account)");
  await expect(pooled).toContainText("ana.vale in E9: 30 messages, link basis: case documents; 12 repeated messages removed");
  await expect(pooled).toContainText("Ryuzaki did not establish that these accounts are one person.");
  await expect(pooled).not.toContainText("Questioned writing pooled");
  await expect(page.getByTestId("ws-question")).toContainText("70 messages used (pooled with 1 linked account)");
  await expect(page.getByText(/^Pooled known side: the messages of 2 accounts/)).toBeVisible();

  if (SHOTS) {
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole("region", { name: "The question" }).screenshot({ path: `${SHOTS}/report-1440.png` });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole("region", { name: "The question" }).screenshot({ path: `${SHOTS}/report-390.png` });
  }
});
