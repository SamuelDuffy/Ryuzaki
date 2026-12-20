// The comparison bench (home page): pick a questioned account and a known person from the evidence
// pool, compare, and read the summary. The API is mocked; the demo files are synthetic.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";

const SPEAKERS: Record<string, [string, number][]> = {
  "harbour-crew-discord.json": [["Bob", 70], ["Alice", 60]],
  "texts-bob25.txt": [["bob25", 55], ["Jo", 40]],
  "harbour-tips-telegram.json": [["bobby_tides", 40], ["nightjar", 40]],
};
const rate = (v: number) => ({ value: v, ci_lower: null, ci_upper: null, numerator: 0, denominator: 0 });
const outcome = (s: number, n: number, x: number) => ({
  n_authors: 50, n_pairs: 60, supports: rate(s), inconclusive: rate(n), inconsistent: rate(x), misleading_lr: rate(0),
});

async function mockApi(
  page: Page,
  sent: string[],
  decision: "SUPPORTS" | "INCONCLUSIVE" = "SUPPORTS",
  extra: Record<string, unknown> = {},
) {
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const ok = (body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    if (path === "/v1/models") return ok({ models: [{ model_profile: "luar", is_mock: false, calibrated: true }] });
    if (path === "/v1/parse-preview") {
      if ((req.postData() ?? "").includes("broken.txt"))
        return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ code: "internal_error", message: "x" }) });
      const name = Object.keys(SPEAKERS).find((n) => (req.postData() ?? "").includes(n)) ?? "";
      const format = name.endsWith(".txt") ? "whatsapp" : (["discord", "telegram"].find((f) => name.includes(f)) ?? "telegram");
      return ok({
        format, parser_version: "t", sha256: "ab".repeat(32), n_bytes: 10, n_messages: 100, n_unparsed_lines: 0,
        excluded_reason_counts: {}, warnings: [],
        speakers: SPEAKERS[name]!.map(([speaker, n]) => ({ speaker, n_messages: n, n_tokens: n * 8, first_message_utc: "2024-03-02T09:00:00Z", last_message_utc: "2024-04-04T09:00:00Z" })),
      });
    }
    if (path === "/v1/comparisons" && req.method() === "POST") {
      sent.push(req.postData() ?? "");
      return ok({ job_id: "job-b", status: "COMPLETED", stages_completed: [], model_profile: "luar", warnings: [] });
    }
    if (path === "/v1/comparisons/job-b") return ok({ job_id: "job-b", status: "COMPLETED", stages_completed: [], model_profile: "luar", warnings: [] });
    if (path === "/v1/comparisons/job-b/report")
      return ok({
        job_id: "job-b", status: "COMPLETED",
        report: {
          decision, abstention_reason: decision === "INCONCLUSIVE" ? "evidence_between_thresholds" : null,
          log10_likelihood_ratio: decision === "INCONCLUSIVE" ? 0.3 : 2.8, calibration_population: "synthetic",
          case_validation: {
            writing_register: "forum", calibration_population: "synthetic", validated_run: "r",
            condition_known_messages: 25, condition_questioned_messages: 25, case_known_messages: 25, case_questioned_messages: 25,
            same_author: outcome(0.98, 0.02, 0), different_author: outcome(0.06, 0.1, 0.84), cllr: 0.2, note: "",
          },
          style_features: {
            writing_register: "forum", source_analysis: "s", note: "",
            features: [{ name: "f1", label: "ends messages with no punctuation", units: "fraction", value_known: 0.9, value_questioned: 0.8, percentile_known: 98, percentile_questioned: 96, difference: "similar", shared_unusual: true, validated_auc: 0.68, validated_auc_ci_lower: null, validated_auc_ci_upper: null, validated_n_authors: 50 }],
          },
          ...extra,
        },
      });
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
}

test("bench: questioned on the left, a linked known person on the right, summary with charts", async ({ page }) => {
  const sent: string[] = [];
  await mockApi(page, sent);
  await page.goto("/compare");
  // The stand-alone bench sits under Cases (Compare left the global navigation).
  await expect(page.getByRole("navigation", { name: "Global" }).getByRole("link", { name: "Cases" })).toHaveAttribute("aria-current", "page");
  await page.getByRole("button", { name: "Load demo case" }).click();
  await expect(page.getByText("6 accounts in 3 files").first()).toBeVisible();

  const q = page.getByRole("region", { name: "Questioned writing" });
  await q.getByRole("searchbox").fill("tide");
  await q.getByRole("button", { name: /^bobby_tides / }).click();
  const k = page.getByRole("region", { name: "Known writer" });
  await k.getByRole("searchbox").fill("bob");
  await k.getByRole("button", { name: /^Bob E1/ }).click();
  await k.getByRole("button", { name: "Add another account of the same person" }).click();
  // Files are told apart by exhibit and name, not only by app.
  await k.getByLabel("Known: limit to one file").selectOption("E2");
  await k.getByRole("searchbox").click();
  await k.getByRole("button", { name: /^bob25 / }).click();
  await expect(k.getByText("Linked as one person: your assumption", { exact: false })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toContainText("bobby_tides");

  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("98% (0 of 0; no interval)")).toBeVisible();
  await expect(page.getByRole("img", { name: /for the same writer/ })).toBeVisible();
  await expect(page.getByText("Each habit is weak evidence on its own", { exact: false })).toBeVisible();
  // Known = Bob (file_a), questioned = bobby_tides (file_b), bob25 pooled into the known side.
  expect(sent[0]).toContain('name="speaker_a"\r\n\r\nBob');
  expect(sent[0]).toContain('name="speaker_b"\r\n\r\nbobby_tides');
  expect(sent[0]).toContain('"speaker":"bob25"');
});

async function pickPair(page: Page) {
  await page.getByRole("button", { name: "Load demo case" }).click();
  await expect(page.getByText("6 accounts in 3 files").first()).toBeVisible();
  const q = page.getByRole("region", { name: "Questioned writing" });
  await q.getByRole("searchbox").fill("tide");
  await q.getByRole("button", { name: /^bobby_tides / }).click();
  const k = page.getByRole("region", { name: "Known writer" });
  await k.getByRole("searchbox").fill("bob");
  await k.getByRole("button", { name: /^Bob E1/ }).click();
  return { q, k };
}

test("bench: nicknames label the question and result, the full report link opens the job", async ({ page }) => {
  const sent: string[] = [];
  await mockApi(page, sent);
  await page.goto("/compare");
  const { q, k } = await pickPair(page);
  await q.getByLabel("Nickname").fill("Anon");
  await k.getByLabel("Nickname").fill("Bobby");
  const h1 = page.getByRole("heading", { level: 1 });
  await expect(h1).toContainText("Anon");
  await expect(h1).toContainText("Bobby");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("The writing of Anon is consistent with Bobby.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Full report" })).toHaveAttribute("href", "/report/job-b");
  // A nickname is a label only: the account names go to the API.
  expect(sent[0]).toContain('name="speaker_b"\r\n\r\nbobby_tides');
  // Removing the questioned account brings the search back and disables Compare.
  await q.getByRole("button", { name: "Remove bobby_tides" }).click();
  await expect(q.getByRole("searchbox")).toBeVisible();
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
  await expect(page.getByText("Choose an account on each side.")).toBeVisible();
});

test("bench: an inconclusive result gives its reason, not a direction", async ({ page }) => {
  await mockApi(page, [], "INCONCLUSIVE");
  await page.goto("/compare");
  await pickPair(page);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("Inconclusive", { exact: true }).first()).toBeVisible();
  await expect(page.locator("p", { hasText: "consistent with" })).toHaveCount(0);
});

test("bench: an unreadable file says so in the pool and offers no accounts", async ({ page }) => {
  await mockApi(page, []);
  await page.goto("/compare");
  await page.locator('input[type="file"]').setInputFiles({ name: "broken.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Couldn’t read this file. Is the Ryuzaki service running?")).toBeVisible();
  await expect(page.getByText("Add files to the evidence pool below, then pick an account here.").first()).toBeVisible();
});

test("bench: strength is stated at the supported bound, and an unvalidated condition says so", async ({ page }) => {
  // LR 2.8 (moderately strong on its own) is beyond the synthetic supported range [-1.5, 1.2].
  await mockApi(page, [], "SUPPORTS", {
    log10_lr_bounds: {
      method: "elub", lower: -1.5, upper: 1.2, source_run: "r", condition_known_messages: 25,
      condition_questioned_messages: 25, n_same_pairs: 40, n_diff_pairs: 60, n_authors: 30,
    },
    mismatch_conditions: [
      { axis: "time_gap", cell: "1 to 6 months", writing_register: "forum", source_analysis: "s", status: "no_data" },
      { axis: "short_questioned", cell: "5 to 9 questioned messages", writing_register: "forum", source_analysis: "s",
        status: "validated", same_author: null, different_author: null },
    ],
  });
  await page.goto("/compare");
  await pickPair(page);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByTestId("bench-bound")).toHaveText("log10 LR −1.50 to 1.20 (strength stated at the bound)");
  await expect(page.locator("dt:has-text('Strength') + dd")).toHaveText("moderate");
  const conds = page.getByTestId("bench-conditions");
  await expect(conds).toHaveText("Not validated for this condition: time gap: 1 to 6 months (no data)");
  await expect(page.getByText("ENFSI Guideline for Evaluative Reporting in Forensic Science (2015)", { exact: false })).toBeVisible();
});

test("bench: the summary words its facts exactly as the full and printable reports (T04)", async ({ page }) => {
  // The shared synthetic parity fixture (tests/w1_g_api/test_audit_report.py checks the print).
  const dir = join(__dirname, "..", "..", "..", "tests", "fixtures", "synthetic_only", "report_parity");
  const body = JSON.parse(readFileSync(join(dir, "t04_report.json"), "utf-8")) as { report: Record<string, unknown> };
  const expected = new Map(JSON.parse(readFileSync(join(dir, "t04_facts.json"), "utf-8")) as [string, string][]);
  await mockApi(page, [], "INCONCLUSIVE", body.report);
  await page.goto("/compare");
  await pickPair(page);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByTestId("bench-bound")).toBeVisible();
  const shown = (await page
    .locator("[data-fact]")
    .evaluateAll((els) =>
      els.map((e) => [e.getAttribute("data-fact") ?? "", e.textContent.replace(/\s+/g, " ").trim()]),
    )) as [string, string][];
  for (const [k, text] of shown) expect(text, k).toBe(expected.get(k));
  // What the summary must carry: reason, LR with its bound, population, what is withheld, and
  // both error rates with distinct authors.
  expect(new Set(shown.map(([k]) => k))).toEqual(
    new Set([
      "reason",
      "lr",
      "lr.bounds",
      "lr.sentence",
      "elig.0.state",
      "elig.0.withheld",
      "elig.2.state",
      "elig.3.state",
      "elig.3.withheld",
      "cell.0.title",
      "cell.1.title",
      "validation.same_author.supports",
      "validation.different_author.supports",
      "validation.same_author.n_authors",
      "validation.different_author.n_authors",
      "population",
    ]),
  );
});

// ---- T02: an immutable comparison specification from Cross-compare -------------------------
const CASE_ID = "0123456789abcdef0123456789abcdef";
const SCREEN = "5".repeat(32);
const SPEC_A = "c".repeat(32);
const SPEC_B = "d".repeat(32);
const casePreview = (format: string, speakers: [string, number][], mapping: unknown = null) => ({
  format, parser_version: "p1", sha256: "ab".repeat(32), n_bytes: 900, n_messages: 90, n_unparsed_lines: 0,
  excluded_reason_counts: {}, warnings: [], mapping,
  register_check: { status: "unavailable", writing_register: null, supported: null, reason: "no_register_gate", gate_score: null, gate_score_semantics: null, n_messages: 0, min_messages: 5, model_profile: null, gate_version: null },
  speakers: speakers.map(([speaker, n]) => ({ speaker, n_messages: n, n_tokens: n * 8, first_message_utc: null, last_message_utc: null })),
});
const MAPPING = { speaker: "sender", text: "body", timestamp: null, conversation_id: null };
const SPEC_CASE = {
  case_id: CASE_ID, name: "Synthetic inquiry", description: "", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  retention_days: 30, delete_after: "2026-12-31T00:00:00Z", n_files: 2, n_comparisons: 0, n_links: 0,
  choices: { known: null, questioned: null }, notes: "", notes_revision: 0, links: [], comparisons: [],
  files: [
    { file_id: "E1", filename: "tips.txt", added_at: "2026-12-01T00:00:00Z", tags: [], preview: casePreview("txt", [["Anon Q", 40]]) },
    { file_id: "E2", filename: "crew.csv", added_at: "2026-12-01T00:00:00Z", tags: [], mapping_source: "examiner", preview: casePreview("mapped", [["Cand A", 50], ["Cand B", 45]], MAPPING) },
  ],
};
const src = (file_id: string, account: string, mapped = false) => ({
  file_id, account, sha256: "ab".repeat(32), n_bytes: 900, format: mapped ? "mapped" : "txt",
  mapping: mapped ? MAPPING : null, mapping_source: mapped ? "examiner" : null,
});
const specOf = (id: string, known: string, supersedes: string | null = null) => ({
  spec_version: "comparison-spec-v1", spec_id: id, spec_sha256: id + id, case_id: CASE_ID, created_at: "2026-12-02T00:00:00Z",
  questioned: src("E1", "Anon Q"), known: [src("E2", known, true)], declared_register: "email_technical",
  model_profile: "luar", model_version: "luar-v7", is_mock: false,
  selection: { parser_version: "p1", speaker_match: "exact", known_side: "single_account", quality_config_sha256: "q".repeat(64), profile_rules_sha256: null },
  screening: { screening_id: SCREEN, time: "2026-12-02T00:00:00Z", mode: "one_vs_all", n_pairs: 2 }, supersedes,
});
const READY = { status: "ready", problems: [] };

async function mockSpecApi(page: Page, check: unknown = READY) {
  const sent: { path: string; body: string }[] = [];
  await mockApi(page, []);
  await page.route(`**/v1/cases/${CASE_ID}**`, async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const ok = (body: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (req.method() === "POST") sent.push({ path, body: req.postData() ?? "" });
    if (path === `/v1/cases/${CASE_ID}`) return ok(SPEC_CASE);
    if (path.endsWith("/content")) return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic" });
    if (path === `/v1/cases/${CASE_ID}/specs`) {
      const body = JSON.parse(req.postData() ?? "{}");
      const spec = body.supersedes ? specOf(SPEC_B, body.known[0].account, body.supersedes) : specOf(SPEC_A, "Cand B");
      return ok({ spec, check: READY }, 201);
    }
    if (path === `/v1/cases/${CASE_ID}/specs/${SPEC_A}`) return ok({ spec: specOf(SPEC_A, "Cand B"), check });
    if (path === `/v1/cases/${CASE_ID}/specs/${SPEC_A}/comparisons` || path === `/v1/cases/${CASE_ID}/specs/${SPEC_B}/comparisons`)
      return ok({ job_id: "job-b", status: "COMPLETED", stages_completed: [], model_profile: "luar", warnings: [] }, 201);
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  return sent;
}

test("T02 bench: a Cross-compare pair is pinned as a spec, confirmed, then scored from the case", async ({ page }) => {
  const sent = await mockSpecApi(page);
  const direct: string[] = [];
  page.on("request", (r) => r.method() === "POST" && new URL(r.url()).pathname === "/v1/comparisons" && direct.push(r.url()));
  await page.goto(`/?case=${CASE_ID}&pair=${SCREEN}.0.1`);
  const spec = page.getByRole("region", { name: "Comparison specification" });
  await expect(spec).toContainText("Technical email (declared)");
  await expect(spec).toContainText("read with the saved mapping (account ← sender, text ← body)");
  await expect(spec).toContainText("exploratory Cross-compare screen of 2 pairs");
  await expect(spec).toContainText("luar · luar-v7");
  expect(JSON.parse(sent[0]!.body)).toEqual({ screening_pair: `${SCREEN}.0.1` });
  // The URL now names the pinned spec, not the screen pair and never an account.
  await expect(page).toHaveURL(`/case/${CASE_ID}/compare?spec=${SPEC_A}`);
  await expect(page.getByRole("region", { name: "Questioned writing" })).toContainText("Anon Q");
  await expect(page.getByRole("region", { name: "Known writer" })).toContainText("Cand B");
  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await expect(compare).toBeDisabled();
  await spec.getByLabel("I have checked this specification").check();
  await compare.click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  const run = sent.find((s) => s.path.endsWith(`/specs/${SPEC_A}/comparisons`));
  expect(JSON.parse(run!.body)).toEqual({ confirmed_spec_sha256: SPEC_A + SPEC_A });
  expect(direct).toEqual([]);
});

test("T02 bench: editing the pair needs a new spec, which keeps the screen and options", async ({ page }) => {
  const sent = await mockSpecApi(page);
  await page.goto(`/?case=${CASE_ID}&spec=${SPEC_A}`);
  const spec = page.getByRole("region", { name: "Comparison specification" });
  await spec.getByLabel("I have checked this specification").check();
  const k = page.getByRole("region", { name: "Known writer" });
  await k.getByRole("button", { name: "Remove Cand B" }).click();
  await k.getByRole("searchbox").fill("Cand");
  await k.getByRole("button", { name: /^Cand A / }).click();
  await expect(spec).toContainText("You changed the accounts");
  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await expect(compare).toBeDisabled();
  await spec.getByRole("button", { name: "Save as a new specification" }).click();
  await expect(page).toHaveURL(`/case/${CASE_ID}/compare?spec=${SPEC_B}`);
  const made = JSON.parse(sent.find((s) => s.path.endsWith("/specs"))!.body);
  expect(made).toEqual({
    questioned: { file_id: "E1", account: "Anon Q" }, known: [{ file_id: "E2", account: "Cand A" }],
    declared_register: "email_technical", model_profile: "luar", supersedes: SPEC_A,
  });
  await expect(spec).toContainText("exploratory Cross-compare screen of 2 pairs");
  // The new spec is confirmed on its own.
  await expect(compare).toBeDisabled();
  await spec.getByLabel("I have checked this specification").check();
  await compare.click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  expect(sent.some((s) => s.path.endsWith(`/specs/${SPEC_B}/comparisons`))).toBe(true);
});

test("T07 bench: the spec shows its pinned evidence checks; identical sides can't be confirmed", async ({ page }) => {
  await mockSpecApi(page);
  const evidence = (issues: unknown[]) => ({
    checks_version: "evidence-checks-v1", checks_sha256: "e".repeat(64), params: {}, status: "review",
    known: {}, questioned: {}, issues, limits: "They do not detect machine-generated text or deliberate imitation.",
  });
  const copied = { code: "copied_text", severity: "review", effect: "may_inflate_similarity", side: "across", counts: {},
    message: "3 questioned messages of 6 or more words repeat a known message word for word.", effect_text: "Shared text." };
  let issues: unknown[] = [copied];
  await page.route(`**/v1/cases/${CASE_ID}/specs/${SPEC_A}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ spec: { ...specOf(SPEC_A, "Cand B"), evidence_quality: evidence(issues) }, check: READY }) }),
  );
  await page.goto(`/?case=${CASE_ID}&spec=${SPEC_A}`);
  const spec = page.getByRole("region", { name: "Comparison specification" });
  await expect(spec.getByTestId("spec-evidence")).toContainText("repeat a known message word for word");
  await expect(spec.getByTestId("spec-evidence")).toContainText("deliberate imitation");
  await spec.getByLabel("I have checked this specification and its evidence checks").check();
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeEnabled();

  issues = [{ ...copied, code: "identical_evidence", effect: "not_comparable", message: "30 of 30 questioned messages of 3 or more words also appear on the known side." }];
  await page.reload();
  await expect(spec.getByTestId("spec-not-comparable")).toBeVisible();
  await expect(page.getByLabel("I have checked this specification")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
});

test("T02 bench: changed evidence blocks the rerun with its reason", async ({ page }) => {
  await mockSpecApi(page, {
    status: "blocked",
    problems: [{ code: "evidence_changed", file_id: "E2", message: "This file's content differs from the specified SHA-256." }],
  });
  await page.goto(`/?case=${CASE_ID}&spec=${SPEC_A}`);
  await expect(page.getByTestId("spec-blocked")).toContainText("E2: This file's content differs from the specified SHA-256.");
  await expect(page.getByLabel("I have checked this specification")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
});

test("T03 bench: a challenged genre is confirmed by the examiner and the spec run again", async ({ page }) => {
  const sent = await mockSpecApi(page);
  let reports = 0;
  await page.route("**/v1/comparisons/job-b/report", async (route) => {
    if (reports++ > 0) return route.fallback(); // the confirmed run: mockApi's SUPPORTS report
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        job_id: "job-b",
        status: "INCONCLUSIVE",
        report: {
          decision: "INCONCLUSIVE",
          abstention_reason: "genre_not_confirmed",
          log10_likelihood_ratio: null,
          calibration_population: null,
          case_validation: null,
          eligibility: {
            coverage_metadata: true,
            genre_check: { declared: "email_technical", detected_known: "irc", detected_questioned: "irc", challenged: true, confirmed: false },
            conditions: [],
          },
        },
      }),
    });
  });
  await page.goto(`/?case=${CASE_ID}&spec=${SPEC_A}`);
  const spec = page.getByRole("region", { name: "Comparison specification" });
  await spec.getByLabel(/I have checked this specification/).check();
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  const box = page.getByTestId("genre-confirm");
  await expect(box).toContainText("Declared as Technical email, but the automatic check reads both sides as Group chat.");
  const again = box.getByRole("button", { name: "Compare again with the declaration confirmed" });
  await expect(again).toBeDisabled();
  await box.getByLabel("I confirm this is Technical email").check();
  await again.click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  const runs = sent.filter((s) => s.path.endsWith(`/specs/${SPEC_A}/comparisons`)).map((s) => JSON.parse(s.body));
  expect(runs).toEqual([
    { confirmed_spec_sha256: SPEC_A + SPEC_A },
    { confirmed_spec_sha256: SPEC_A + SPEC_A, confirm_declared_register: "email_technical" },
  ]);
});

// ---- Review findings G4: every Bench submission path is gated; the LR keeps its population ----
const EV_SHA = "e".repeat(64);
const EV_LIMITS = "They do not detect machine-generated text or deliberate imitation.";
const evIssue = (code: string, effect: string, message: string) => ({
  code, severity: "review", effect, side: "across", counts: {}, message, effect_text: `Effect of ${code}.`,
});
const evChecks = (issues: unknown[]) => ({
  checks_version: "evidence-checks-v1", checks_sha256: EV_SHA, params: {}, status: "review", known: {}, questioned: {}, issues, limits: EV_LIMITS,
});

async function mockEvidence(page: Page, body: unknown) {
  const asked: string[] = [];
  await page.route("**/v1/evidence-checks", (route) => {
    asked.push(route.request().postData() ?? "");
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  return asked;
}

test("G4 bench: a direct comparison waits for the evidence review of exactly what it sends, and sends it", async ({ page }) => {
  const sent: string[] = [];
  await mockApi(page, sent);
  const asked = await mockEvidence(page, evChecks([evIssue("copied_text", "may_inflate_similarity", "3 questioned messages of 6 or more words repeat a known message word for word.")]));
  await page.goto("/compare");
  const { k } = await pickPair(page);
  await k.getByRole("button", { name: "Add another account of the same person" }).click();
  await k.getByLabel("Known: limit to one file").selectOption("E2");
  await k.getByRole("searchbox").click();
  await k.getByRole("button", { name: /^bob25 / }).click();
  const box = page.getByTestId("evidence-checks");
  await expect(box).toContainText("repeat a known message word for word");
  await expect(box).toContainText("deliberate imitation");
  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await expect(compare).toBeDisabled();
  await expect(page.getByText("Review the evidence checks above to compare.")).toBeVisible();
  // The checks read the same sides Compare sends: Bob as side A with bob25 pooled, bobby_tides questioned.
  const last = asked.at(-1)!;
  expect(last).toContain('name="speaker_a"\r\n\r\nBob');
  expect(last).toContain('name="speaker_b"\r\n\r\nbobby_tides');
  expect(last).toContain('"speaker":"bob25"');
  await box.getByLabel("I have reviewed these evidence issues").check();
  await compare.click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  expect(sent).toHaveLength(1);
  expect(sent[0]).toContain(`name="evidence_review"\r\n\r\n${JSON.stringify({ checks_sha256: EV_SHA, reviewed: ["copied_text"] })}`);
  expect(sent[0]).toContain('"speaker":"bob25"');
});

test("G4 bench: identical evidence turns direct Compare off", async ({ page }) => {
  const sent: string[] = [];
  await mockApi(page, sent);
  await mockEvidence(page, evChecks([evIssue("identical_evidence", "not_comparable", "30 of 30 questioned messages of 3 or more words also appear on the known side.")]));
  await page.goto("/compare");
  await pickPair(page);
  await expect(page.getByTestId("evidence-checks").getByRole("alert")).toHaveText(
    "The two sides are largely the same text, so Compare is off for this pair.",
  );
  await expect(page.getByLabel("I have reviewed these evidence issues")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
  await expect(page.getByText("The two sides are largely the same text.", { exact: true })).toBeVisible();
  expect(sent).toEqual([]);
});

test("G4 bench: withdrawing the spec confirmation also stops the genre rerun", async ({ page }) => {
  const sent = await mockSpecApi(page);
  await page.route("**/v1/comparisons/job-b/report", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        job_id: "job-b",
        status: "INCONCLUSIVE",
        report: {
          decision: "INCONCLUSIVE", abstention_reason: "genre_not_confirmed", log10_likelihood_ratio: null,
          calibration_population: null, case_validation: null,
          eligibility: {
            coverage_metadata: true, conditions: [],
            genre_check: { declared: "email_technical", detected_known: "irc", detected_questioned: "irc", challenged: true, confirmed: false },
          },
        },
      }),
    }),
  );
  await page.goto(`/?case=${CASE_ID}&spec=${SPEC_A}`);
  const spec = page.getByRole("region", { name: "Comparison specification" });
  const confirmSpec = spec.getByLabel(/I have checked this specification/);
  await confirmSpec.check();
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  const box = page.getByTestId("genre-confirm");
  await box.getByLabel("I confirm this is Technical email").check();
  const again = box.getByRole("button", { name: "Compare again with the declaration confirmed" });
  await expect(again).toBeEnabled();
  // The examiner withdraws the spec confirmation: no submission path is left.
  await confirmSpec.uncheck();
  await expect(again).toBeDisabled();
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeDisabled();
  const runs = () => sent.filter((s) => s.path.endsWith(`/specs/${SPEC_A}/comparisons`));
  expect(runs()).toHaveLength(1);
  // Confirmed again, the rerun is available and carries the confirmation.
  await confirmSpec.check();
  await again.click();
  await expect.poll(() => runs().length).toBe(2);
  expect(JSON.parse(runs()[1]!.body)).toEqual({ confirmed_spec_sha256: SPEC_A + SPEC_A, confirm_declared_register: "email_technical" });
});

test("G4 bench: client navigation to another spec reference in the same case loads that spec", async ({ page }) => {
  const SPEC_C = "f".repeat(32);
  const sent = await mockSpecApi(page);
  await page.route(`**/v1/cases/${CASE_ID}/specs/${SPEC_C}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ spec: specOf(SPEC_C, "Cand A"), check: READY }) }),
  );
  await page.route(`**/v1/cases/${CASE_ID}/specs/${SPEC_C}/comparisons`, (route) => {
    sent.push({ path: new URL(route.request().url()).pathname, body: route.request().postData() ?? "" });
    return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ job_id: "job-b", status: "COMPLETED", stages_completed: [], model_profile: "luar", warnings: [] }) });
  });
  const push = (url: string) =>
    page.evaluate((u) => (window as unknown as { next: { router: { push: (h: string) => void } } }).next.router.push(u), url);
  const known = page.getByRole("region", { name: "Known writer" });
  const spec = page.getByRole("region", { name: "Comparison specification" });
  const compare = page.getByRole("button", { name: "Compare", exact: true });

  // From the direct Bench of the case to a spec of the same case.
  await page.goto(`/?case=${CASE_ID}`);
  await expect(page.locator("#main").getByText("Synthetic inquiry")).toBeVisible();
  await expect(spec).toHaveCount(0);
  await push(`/?case=${CASE_ID}&spec=${SPEC_A}`);
  await expect(known).toContainText("Cand B");
  await spec.getByLabel(/I have checked this specification/).check();
  await expect(compare).toBeEnabled();

  // From spec A to spec C: C's sides, and C needs its own confirmation.
  await push(`/?case=${CASE_ID}&spec=${SPEC_C}`);
  await expect(known).toContainText("Cand A");
  await expect(known).not.toContainText("Cand B");
  await expect(spec.getByLabel(/I have checked this specification/)).not.toBeChecked();
  await expect(compare).toBeDisabled();
  await spec.getByLabel(/I have checked this specification/).check();
  await compare.click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  const runs = sent.filter((s) => s.path.endsWith("/comparisons")).map((s) => s.path);
  expect(runs).toEqual([`/v1/cases/${CASE_ID}/specs/${SPEC_C}/comparisons`]);
});

test("G4 bench: an LR names its reference population even when validation results are unavailable", async ({ page }) => {
  await mockApi(page, [], "SUPPORTS", { case_validation: null, calibration_population: "synthetic forum writers" });
  await page.goto("/compare");
  await pickPair(page);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.locator('[data-fact="lr"]')).toBeVisible();
  const line = page.getByTestId("bench-population");
  await expect(line).toHaveText(
    "Calibrated on synthetic forum writers. Unavailable: no validation results match this comparison’s conditions.",
  );
  await expect(line.locator('[data-fact="population"]')).toHaveText("synthetic forum writers");
  await expect(page.locator('[data-fact="population"]')).toHaveCount(1);
});

// ---- Review round 2 (G4): Bench state follows client navigation between cases and specs ----
const pushUrl = (page: Page, url: string) =>
  page.evaluate((u) => (window as unknown as { next: { router: { push: (h: string) => void } } }).next.router.push(u), url);

test("G4 bench: evidence checks and results follow the case, not only the exhibit and account names", async ({ page }) => {
  const CASE_2 = "fedcba9876543210fedcba9876543210";
  const SHA_1 = "1".repeat(64);
  const SHA_2 = "2".repeat(64);
  const sent: string[] = [];
  await mockApi(page, sent);
  // Two cases with the same exhibits and account names, but different file contents.
  await page.route(/\/v1\/cases\/[0-9a-f]{32}(\/.*)?$/, (route) => {
    const path = new URL(route.request().url()).pathname;
    const id = path.split("/")[3] ?? "";
    if (path.endsWith("/content"))
      return route.fulfill({ status: 200, contentType: "application/octet-stream", body: `synthetic-${id === CASE_ID ? "one" : "two"}` });
    if (path === `/v1/cases/${id}`)
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ ...SPEC_CASE, case_id: id, name: id === CASE_ID ? "Synthetic one" : "Synthetic two" }),
      });
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  const asked: string[] = [];
  await page.route("**/v1/evidence-checks", (route) => {
    const two = (route.request().postData() ?? "").includes("synthetic-two");
    asked.push(two ? "two" : "one");
    const checks = evChecks([evIssue("copied_text", "may_inflate_similarity", "3 questioned messages of 6 or more words repeat a known message word for word.")]);
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...checks, checks_sha256: two ? SHA_2 : SHA_1 }) });
  });
  const preset = `&q=${encodeURIComponent("E1:Anon Q")}&k=${encodeURIComponent("E2:Cand B")}`;
  const reviewed = page.getByTestId("evidence-checks").getByLabel("I have reviewed these evidence issues");
  const compare = page.getByRole("button", { name: "Compare", exact: true });

  await page.goto(`/?case=${CASE_ID}${preset}`);
  await expect(page.locator("#main").getByText("Synthetic one")).toBeVisible();
  await reviewed.check();
  await compare.click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  expect(sent[0]).toContain(`name="evidence_review"\r\n\r\n${JSON.stringify({ checks_sha256: SHA_1, reviewed: ["copied_text"] })}`);
  expect(sent[0]).toContain(`name="case_id"\r\n\r\n${CASE_ID}`);

  // The same E1/E2 names in another case: its own files are checked afresh, the earlier review and
  // result are gone, and Compare waits for the new review.
  await pushUrl(page, `/case/${CASE_2}/compare?${preset.slice(1)}`);
  await expect(page.locator("#main").getByText("Synthetic two")).toBeVisible();
  await expect.poll(() => asked).toEqual(["one", "two"]);
  await expect(page.getByText("Supports", { exact: true })).toHaveCount(0);
  await expect(reviewed).not.toBeChecked();
  await expect(compare).toBeDisabled();
  await reviewed.check();
  await compare.click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  expect(sent).toHaveLength(2);
  expect(sent[1]).toContain(`name="evidence_review"\r\n\r\n${JSON.stringify({ checks_sha256: SHA_2, reviewed: ["copied_text"] })}`);
  expect(sent[1]).toContain(`name="case_id"\r\n\r\n${CASE_2}`);
});

test("G4 bench: a save still pending when the examiner opens another spec does not replace it", async ({ page }) => {
  const SPEC_C = "f".repeat(32);
  const sent = await mockSpecApi(page);
  await page.route(`**/v1/cases/${CASE_ID}/specs/${SPEC_C}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ spec: specOf(SPEC_C, "Cand B"), check: READY }) }),
  );
  await page.route(`**/v1/cases/${CASE_ID}/specs/${SPEC_C}/comparisons`, (route) => {
    sent.push({ path: new URL(route.request().url()).pathname, body: route.request().postData() ?? "" });
    return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify({ job_id: "job-b", status: "COMPLETED", stages_completed: [], model_profile: "luar", warnings: [] }) });
  });
  // Hold the new-spec save until the examiner has moved on.
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  await page.route(`**/v1/cases/${CASE_ID}/specs`, async (route) => {
    await held;
    return route.fallback();
  });
  const spec = page.getByRole("region", { name: "Comparison specification" });
  const known = page.getByRole("region", { name: "Known writer" });

  await page.goto(`/?case=${CASE_ID}&spec=${SPEC_A}`);
  await expect(known).toContainText("Cand B");
  await known.getByRole("button", { name: "Remove Cand B" }).click();
  await known.getByRole("searchbox").fill("Cand");
  await known.getByRole("button", { name: /^Cand A / }).click();
  await spec.getByRole("button", { name: "Save as a new specification" }).click();
  await expect(spec.getByRole("button", { name: "Saving…" })).toBeVisible();

  await pushUrl(page, `/case/${CASE_ID}/compare?spec=${SPEC_C}`);
  await expect(spec).toContainText(SPEC_C.slice(0, 8));
  await expect(known).toContainText("Cand B");
  const saved = page.waitForResponse((r) => new URL(r.url()).pathname === `/v1/cases/${CASE_ID}/specs` && r.request().method() === "POST");
  release();
  await saved;
  // Let the late response land, then check it changed nothing.
  await page.evaluate(() => new Promise((r) => setTimeout(r, 300)));
  await expect(page).toHaveURL(`/case/${CASE_ID}/compare?spec=${SPEC_C}`);
  await expect(spec).toContainText(SPEC_C.slice(0, 8));
  await expect(spec).not.toContainText(SPEC_B.slice(0, 8));
  await expect(known).toContainText("Cand B");
  await expect(known).not.toContainText("Cand A");
  await expect(spec.getByRole("button", { name: "Saving…" })).toHaveCount(0);
  await spec.getByLabel(/I have checked this specification/).check();
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("Supports", { exact: true }).first()).toBeVisible();
  const runs = sent.filter((s) => s.path.endsWith("/comparisons")).map((s) => s.path);
  expect(runs).toEqual([`/v1/cases/${CASE_ID}/specs/${SPEC_C}/comparisons`]);
});

// ---- Review round 3 (G4) ----
test("G4 bench: an upload still pending when the case changes does not land in the new case's pool", async ({ page }) => {
  const CASE_2 = "fedcba9876543210fedcba9876543210";
  await mockApi(page, []);
  const e3 = { file_id: "E3", filename: "case-two-e3.txt", added_at: "2026-12-01T00:00:00Z", tags: [], preview: casePreview("txt", [["Other C", 30]]) };
  const case2 = { ...SPEC_CASE, case_id: CASE_2, name: "Synthetic two", n_files: 3, files: [...SPEC_CASE.files, e3] };
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  const uploads: string[] = [];
  await page.route(/\/v1\/cases\/[0-9a-f]{32}(\/.*)?$/, async (route) => {
    const path = new URL(route.request().url()).pathname;
    const id = path.split("/")[3] ?? "";
    if (path.endsWith("/content")) return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic" });
    if (path === `/v1/cases/${id}/files` && route.request().method() === "POST") {
      uploads.push(id);
      await held; // the upload into the first case answers only after the examiner has moved on
      return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(e3) });
    }
    if (path === `/v1/cases/${id}`)
      return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(id === CASE_ID ? SPEC_CASE : case2) });
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  const pool = page.getByRole("region", { name: "Evidence pool" });

  await page.goto(`/?case=${CASE_ID}`);
  await expect(page.locator("#main").getByText("Synthetic inquiry")).toBeVisible();
  await page.locator('input[type="file"]').setInputFiles({ name: "texts-bob25.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(pool.getByText("texts-bob25.txt")).toBeVisible();
  await expect.poll(() => uploads).toEqual([CASE_ID]);

  await pushUrl(page, `/case/${CASE_2}/compare`);
  await expect(page.locator("#main").getByText("Synthetic two")).toBeVisible();
  await expect(pool.getByText("case-two-e3.txt")).toBeVisible();
  const upload = page.waitForResponse((r) => new URL(r.url()).pathname === `/v1/cases/${CASE_ID}/files`);
  release();
  // The first case's upload (also E3) finishes: the second case's E3 stays its own.
  await upload;
  await page.evaluate(() => new Promise((r) => setTimeout(r, 500)));
  await expect(pool.getByText("case-two-e3.txt")).toBeVisible();
  await expect(pool.getByText("texts-bob25.txt")).toHaveCount(0);
  expect(uploads).toEqual([CASE_ID]);
});

test("G4 bench: a finite likelihood ratio beyond float range is never shown as infinite", async ({ page }) => {
  for (const [lr, side] of [[400, "for the same writer"], [-400, "for different writers"]] as const) {
    await page.unrouteAll({ behavior: "ignoreErrors" });
    await mockApi(page, [], "SUPPORTS", { log10_likelihood_ratio: lr });
    await page.goto("/compare");
    await pickPair(page);
    await page.getByRole("button", { name: "Compare", exact: true }).click();
    const scale = page.getByRole("img", { name: /^Likelihood ratio about/ });
    await expect(scale).toHaveAttribute("aria-label", `Likelihood ratio about 1.0 × 10^400 to 1 ${side}`);
    await expect(scale).toContainText("1.0 × 10^400×");
    await expect(page.getByText(/Infinity/)).toHaveCount(0);
  }
});
