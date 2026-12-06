import { expect, test, type Page, type Route } from "@playwright/test";

// Case history, export and the way back to a saved case (F8), against mocked /v1 routes.
// All names, files and hashes are synthetic.
const CASE_ID = "fedcba9876543210fedcba9876543210";
const VERSION = "profile-luar:profile-luar-test:luar@x";

function gate(n: number) {
  return { status: "detected", writing_register: "sms", supported: true, reason: null, gate_score: 0.9, gate_score_semantics: "uncalibrated_classifier_output", n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" };
}

function preview(sha: string, speaker: string, n: number) {
  return { format: "whatsapp", parser_version: "t", sha256: sha.repeat(32), n_bytes: 900, n_messages: n, n_unparsed_lines: 0, excluded_reason_counts: {}, speakers: [{ speaker, n_messages: n, n_tokens: 100, register_check: gate(n) }], register_check: gate(n), warnings: [] };
}

const FILES = [
  { file_id: "E1", filename: "dee-texts.txt", added_at: "2026-11-29T12:00:00Z", preview: preview("cd", "Dee", 40) },
  { file_id: "E2", filename: "unknown-sender.txt", added_at: "2026-11-29T12:01:00Z", preview: preview("ef", "M", 12) },
];

const SAVED = {
  case_id: CASE_ID,
  name: "Synthetic inquiry",
  created_at: "2026-11-29T12:00:00Z",
  updated_at: "2026-11-29T12:02:00Z",
  retention_days: 30,
  delete_after: "2026-12-29T12:00:00Z",
  n_files: 2,
  choices: { known: { file_id: "E1", account: "Dee" }, questioned: { file_id: "E2", account: "M" } },
  notes: "",
  files: FILES,
};

const ev = (seq: number, event: string, extra: Record<string, unknown> = {}) => ({
  seq,
  time: `2026-11-29T12:0${seq}:00Z`,
  event,
  entry_sha256: String(seq).repeat(64),
  ...extra,
});

const HISTORY = {
  case_id: CASE_ID,
  audit_persistent: false,
  events: [
    ev(0, "case_created", { retention_days: 30, delete_after: "2026-12-29T12:00:00Z" }),
    ev(1, "case_file_added", { file_id: "E1", format: "whatsapp", file_bytes: 900, file_sha256: "cd".repeat(32) }),
    ev(2, "case_updated", { changed: ["choices"] }),
    ev(3, "plan_proposed", { tool: "compare_accounts" }),
    ev(4, "plan_approved", { tool: "compare_accounts", known_file_id: "E1", questioned_file_id: "E2" }),
    ev(5, "comparison_started", { job_id: "job-old-1234", decision: "INCONCLUSIVE" }),
    ev(6, "comparison_deleted", { job_id: "job-old-1234" }),
    ev(7, "comparison_started", { job_id: "job-new-5678", decision: "SUPPORTS", pooled_known: [{ file_id: "E3", link_basis: "case_documents" }] }),
    ev(8, "report_exported", { job_id: "job-new-5678" }),
  ],
};

type Seen = { method: string; path: string; body: string };

async function mockApi(page: Page, extra?: (r: Seen, route: Route) => Promise<void> | undefined) {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const r = { method: req.method(), path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (data: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    const answered = extra?.(r, route);
    if (answered) return answered;
    if (r.path === "/v1/models")
      return ok({ models: [{ model_profile: "luar", model_version: VERSION, is_mock: false, description: "", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null }] });
    if (r.path === "/v1/models/luar/rules")
      return ok({
        model_profile: "luar",
        model_version: VERSION,
        registers: { sms: { calibration_population: "synthetic sms", min_known: 10, min_questioned: 5, max_known_used: 50, max_questioned_used: 50, bands: [] } },
        unsupported_registers: ["essay"],
      });
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [{ ...SAVED, files: undefined, choices: undefined, notes: undefined }] });
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return ok(SAVED);
    if (r.path.startsWith(`/v1/cases/${CASE_ID}/files/`))
      return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic bytes" });
    if (r.path === `/v1/cases/${CASE_ID}/history`) return ok(HISTORY);
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

test("history: lists the case's events in plain words, exports the setup, closes back to its button", async ({ page }) => {
  await mockApi(page);
  await page.goto(`/workspace?case=${CASE_ID}`);
  const bar = page.getByRole("region", { name: "Saved case" });
  await expect(bar.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  // The case id is not left in the address bar.
  await expect(page).toHaveURL(/127\.0\.0\.1:\d+\/workspace$/);

  const toggle = bar.getByRole("button", { name: "Case history" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  const panel = page.getByRole("region", { name: "Case history" });
  await expect(panel.getByRole("heading", { name: "Case history" })).toBeFocused();
  const items = panel.getByRole("listitem");
  await expect(items).toHaveCount(9);
  await expect(items.nth(0)).toContainText("Case saved, to be kept 30 days (until 29 Dec 2026)");
  await expect(items.nth(1)).toContainText("Added E1 (whatsapp, 900 bytes)");
  await expect(items.nth(2)).toContainText("Changed the known and questioned choice");
  await expect(items.nth(3)).toContainText("The assistant proposed a comparison");
  await expect(items.nth(4)).toContainText("You approved the assistant’s proposal: questioned writing in E2, known writing in E1");
  await expect(items.nth(5)).toContainText("Comparison run (job job-old-). Result: inconclusive");
  await expect(items.nth(7)).toContainText("Known writing included 1 linked account (E3), your assumption");
  await expect(items.nth(6)).toContainText("Comparison report deleted (job job-old-)");
  await expect(items.nth(8)).toContainText("Printable report opened (job job-new-)");
  await expect(items.nth(0).locator("time")).toHaveAttribute("datetime", "2026-11-29T12:00:00Z");
  await expect(panel.getByText(/keeps its record in memory only/)).toBeVisible();

  // The printable report link is the latest comparison that still exists.
  await expect(panel.getByRole("link", { name: "Open the printable report" })).toHaveAttribute(
    "href",
    /\/v1\/comparisons\/job-new-5678\/report\/document$/,
  );

  const [download] = await Promise.all([
    page.waitForEvent("download"),
    panel.getByRole("button", { name: "Download comparison setup" }).click(),
  ]);
  expect(download.suggestedFilename()).toBe("comparison-setup-fedcba98.json");
  const path = await download.path();
  const text = (await import("node:fs")).readFileSync(path!, "utf8");
  const setup = JSON.parse(text);
  expect(setup.kind).toBe("ryuzaki-comparison-setup");
  expect(setup.case_id).toBe(CASE_ID);
  expect(setup.job_id).toBe("job-new-5678");
  expect(setup.exhibits).toEqual([
    { file_id: "E1", sha256: "cd".repeat(32), format: "whatsapp", parser_version: "t", n_bytes: 900, n_messages: 40, n_accounts: 1 },
    { file_id: "E2", sha256: "ef".repeat(32), format: "whatsapp", parser_version: "t", n_bytes: 900, n_messages: 12, n_accounts: 1 },
  ]);
  expect(setup.known).toEqual({ file_id: "E1", account: "Dee" });
  expect(setup.questioned).toEqual({ file_id: "E2", account: "M" });
  expect(setup.rules).toEqual({ source: "deployed profile", model_profile: "luar", model_version: VERSION });
  expect(setup.pooled.known).toEqual([{ file_id: "E3", link_basis: "case_documents" }]);
  expect(setup.pooled.questioned).toBeNull();
  // No file names, case name or notes.
  expect(text).not.toContain("dee-texts.txt");
  expect(text).not.toContain("Synthetic inquiry");
  await expect(panel.getByText(/Downloaded the comparison setup/)).toBeVisible();

  await panel.getByRole("button", { name: "Close history" }).click();
  await expect(page.getByRole("region", { name: "Case history" })).toHaveCount(0);
  await expect(toggle).toBeFocused();
});

test("history: Compare from a saved case records it, and Back to the case reopens the case", async ({ page }) => {
  const seen = await mockApi(page, (r, route) => {
    const job = { job_id: "job-ws", status: "COMPLETED", stages_completed: [], model_profile: "luar", model_version: "x", created_at: "2026-11-29T00:00:00Z", expires_at: "2026-11-29T01:00:00Z", warnings: [] };
    if (r.path === "/v1/comparisons") return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(job) });
    if (r.path === "/v1/comparisons/job-ws") return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(job) });
    return undefined;
  });
  await page.goto(`/workspace?case=${CASE_ID}`);
  await expect(page.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  await expect(page.getByText(/Rules from the deployed profile/)).toBeVisible();
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/report/job-ws\\?known=E1&questioned=E2&case=${CASE_ID}$`));
  const create = seen.find((x) => x.path === "/v1/comparisons");
  expect(create?.body).toMatch(new RegExp(`name="case_id"\\r?\\n\\r?\\n${CASE_ID}`));
  // The automatic checks didn't run (service answered 404): nothing claimed about them.
  expect(create?.body).not.toMatch(/name="review_warning_ids"/);

  const back = page.getByRole("link", { name: "Back to the case" });
  await expect(back).toHaveAttribute("href", `/workspace?case=${CASE_ID}`);
  const opens = seen.filter((x) => x.path === `/v1/cases/${CASE_ID}`).length;
  await back.click();
  await expect(page.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  await expect(page.getByRole("button", { name: /unknown-sender\.txt/ })).toBeVisible();
  expect(seen.filter((x) => x.path === `/v1/cases/${CASE_ID}`).length).toBeGreaterThan(opens);
});

test("history: viewing text, alias links and the checks shown before Compare are described in plain words", async ({ page }) => {
  const history = {
    ...HISTORY,
    events: [
      ev(0, "content_viewed", { kind: "removed_text", file_id: "E7", reasons: ["bot"], n_shown: 3 }),
      ev(1, "content_viewed", { kind: "account_messages", file_id: "E2", n_shown: 6 }),
      ev(2, "accounts_linked", { a_file_id: "E1", b_file_id: "E2", link_source: "suggestion", link_basis: "case_documents" }),
      ev(3, "accounts_unlinked", { a_file_id: "E1", b_file_id: "E2", link_source: "suggestion" }),
      ev(4, "comparison_started", { job_id: "job-new-5678", decision: "SUPPORTS", warning_ids: ["same_file", "dates_unknown"], review_phrasing: "deterministic" }),
      ev(5, "content_viewed", { kind: "removed_text", file_id: "E1", reasons: ["bot", "quoted_lines", "signature"], n_shown: 7 }),
    ],
  };
  await mockApi(page, (r, route) =>
    r.path === `/v1/cases/${CASE_ID}/history`
      ? route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(history) })
      : undefined,
  );
  await page.goto(`/workspace?case=${CASE_ID}`);
  const bar = page.getByRole("region", { name: "Saved case" });
  await expect(bar.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  await bar.getByRole("button", { name: "Case history" }).click();
  const items = page.getByRole("region", { name: "Case history" }).getByRole("listitem");
  await expect(items.nth(0)).toContainText("Viewed 3 removed examples (bot messages) in E7");
  await expect(items.nth(1)).toContainText("Viewed 6 messages of one account in E2");
  await expect(items.nth(2)).toContainText(
    "You linked two accounts as one person from a name suggestion (in E1 and E2). Basis: case documents",
  );
  await expect(items.nth(3)).toContainText("You unlinked two accounts (in E1 and E2)");
  await expect(items.nth(4)).toContainText(
    "Automatic checks shown before it: 2 warnings, both sides from the same file; dates unknown on a side",
  );
  await expect(items.nth(5)).toContainText("Viewed 7 removed examples (bot messages, quoted lines and signatures) in E1");
});

test("history: Compare sends the checks shown, and viewing a stored file's text names the case", async ({ page }) => {
  const seen = await mockApi(page, (r, route) => {
    const job = { job_id: "job-ws", status: "COMPLETED", stages_completed: [], model_profile: "luar", model_version: "x", created_at: "2026-11-29T00:00:00Z", expires_at: "2026-11-29T01:00:00Z", warnings: [] };
    const ok = (data: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    if (r.path === "/v1/plan-review")
      return ok({
        warnings: [{ id: "time_gap", check: "dates", level: "warning", text: "The known and questioned writing are about 27 months apart.", action: "Use closer writing.", evidence: [] }],
        phrasing: "deterministic",
        phrasing_rejected_because: [],
        blocks_comparison: false,
        note: "Warnings only.",
      });
    if (r.path === "/v1/removed-sample") return ok({ groups: [] });
    if (r.path === "/v1/comparisons") return ok(job, 201);
    if (r.path === "/v1/comparisons/job-ws") return ok(job);
    return undefined;
  });
  await page.goto(`/workspace?case=${CASE_ID}`);
  await expect(page.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  await expect(page.getByText(/Rules from the deployed profile/)).toBeVisible();

  // Removed text of a stored file: the request names the case and the exhibit.
  const detail = page.locator("#file-detail");
  await detail.getByRole("button", { name: "Review removed text" }).click();
  await expect(detail.getByText(/^Nothing was removed from (this file|this account|these accounts)\.$/)).toBeVisible();
  await expect(detail.getByText("Not recorded", { exact: false })).toHaveCount(0);
  const removed = seen.find((x) => x.path === "/v1/removed-sample")!;
  expect(removed.body).toMatch(new RegExp(`name="case_id"\\r?\\n\\r?\\n${CASE_ID}`));
  expect(removed.body).toMatch(/name="file_id"\r?\n\r?\nE[12]\r?\n/);

  const question = page.locator("section[aria-labelledby='q-title']");
  await expect(question.getByTestId("review-warning")).toContainText("27 months");
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page).toHaveURL(/\/report\/job-ws/);
  const create = seen.find((x) => x.path === "/v1/comparisons")!;
  expect(create.body).toMatch(/name="review_warning_ids"\r?\n\r?\n\["time_gap"\]/);
  expect(create.body).toMatch(/name="review_phrasing"\r?\n\r?\ndeterministic/);
});

test("history: a report not run from a case links back to a fresh workspace; a bad case id is dropped", async ({ page }) => {
  await mockApi(page);
  await page.goto("/report/job-x?known=E1&questioned=E2&case=..%2Fetc");
  await expect(page.getByRole("link", { name: "Back to the case" })).toHaveAttribute("href", "/workspace");
});

test("history: on a saved case the assistant's proposal and the approval are recorded", async ({ page }) => {
  const seen = await mockApi(page, (r, route) => {
    if (r.path === "/v1/plan")
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          proposed_tool: "compare_accounts",
          proposed_args: { files: ["dee-texts.txt", "unknown-sender.txt"], account_a: "Dee", account_b: "M" },
          requires_approval: true,
          note: "Review the plan, then submit it as a comparison.",
        }),
      });
    if (r.path === `/v1/cases/${CASE_ID}/plan-approvals`)
      return route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(ev(9, "plan_approved", { tool: "compare_accounts" })) });
    return undefined;
  });
  await page.goto(`/workspace?case=${CASE_ID}`);
  await expect(page.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  const box = page.getByLabel("Describe the question in your own words");
  await box.fill("did Dee write the messages from M?");
  await box.press("Enter");
  const result = page.getByTestId("agent-result");
  await result.getByRole("button", { name: "Approve", exact: true }).click();
  await expect(result.getByRole("heading", { name: "Plan approved" })).toBeVisible();

  const plan = JSON.parse(seen.find((x) => x.path === "/v1/plan")!.body);
  expect(plan.case_id).toBe(CASE_ID);
  await expect.poll(() => seen.some((x) => x.path.endsWith("/plan-approvals"))).toBe(true);
  const approval = JSON.parse(seen.find((x) => x.path.endsWith("/plan-approvals"))!.body);
  expect(approval).toEqual({
    tool: "compare_accounts",
    known: { file_id: "E1", account: "Dee" },
    questioned: { file_id: "E2", account: "M" },
  });
  // Approving never runs a comparison.
  expect(seen.some((x) => x.path === "/v1/comparisons")).toBe(false);
});
