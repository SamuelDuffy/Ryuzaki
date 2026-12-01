import { expect, test, type Page, type Route } from "@playwright/test";

// Skeptical reviewer (A7) against mocked /v1 routes: warnings only, shown under the assistant's
// proposal and in the question's checks, never blocking. All names and files are synthetic.

type Seen = { method: string; path: string; body: string };
const CASE_ID = "abcdef0123456789abcdef0123456789";

const SAME_FILE = {
  id: "same_file",
  check: "same_source",
  level: "warning",
  text: "Both sides come from the same file (E1).",
  action: "If you can, take the known writing from a different file or time.",
  evidence: ["artifacts/analyses/x18_topic_warning-forum-3c6312c2/report.json"],
};
const TIME_GAP = {
  id: "time_gap",
  check: "dates",
  level: "warning",
  text: "The known and questioned writing are about 27 months apart.",
  action: "If you have known writing from closer to the questioned period, use it or compare both.",
  evidence: [],
};

function review(warnings: unknown[], phrasing = "deterministic") {
  return {
    warnings,
    phrasing,
    phrasing_rejected_because: [],
    blocks_comparison: false,
    note: "Warnings only: they never block the comparison, change a choice or a score.",
  };
}

const PROPOSAL = {
  proposed_tool: "compare_accounts",
  proposed_args: { files: ["harbor-crew.json"], account_a: "wrenfield", account_b: "k_osei" },
  requires_approval: true,
  note: "Review the plan, then submit it as a comparison.",
};

async function mockApi(page: Page, extra?: (r: Seen, route: Route) => Promise<void> | undefined): Promise<Seen[]> {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const r = { method: req.method(), path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const answered = extra?.(r, route);
    if (answered) return answered;
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

const json = (route: Route, data: unknown, status = 200) =>
  route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });

test("review: warnings appear under the proposal, structure only is sent, and Approve stays open", async ({ page }) => {
  const seen = await mockApi(page, (r, route) => {
    if (r.path === "/v1/plan") return json(route, PROPOSAL);
    if (r.path === "/v1/plan-review") return json(route, review([SAME_FILE]));
    return undefined;
  });
  await page.goto("/mock/workspace");
  const box = page.getByLabel("Describe the question in your own words");
  await box.fill("is k_osei the same writer as wrenfield?");
  await box.press("Enter");

  const result = page.getByTestId("agent-result");
  await expect(result.getByRole("heading", { name: "Automatic checks (they don’t block anything)" })).toBeVisible();
  const warning = result.getByTestId("review-warning");
  await expect(warning).toHaveCount(1);
  await expect(warning).toHaveAttribute("data-warning-id", "same_file");
  await expect(warning).toContainText("Both sides come from the same file (E1).");
  await expect(warning).toContainText("take the known writing from a different file");
  // No visible lead in the panel, so the screen-reader prefix says what it is.
  await expect(warning).toContainText("Automatic check, does not block:");
  // The count is announced once, not each warning.
  await expect(result.getByRole("status").filter({ hasText: "automatic check" })).toHaveText("1 automatic check flagged");
  await expect(warning).toHaveAttribute("aria-live", "off");
  await expect(result.getByText(/Ordered and reworded by the local assistant/)).toHaveCount(0);
  await expect(result.getByRole("button", { name: "Approve", exact: true })).toBeEnabled();

  // The request is structure only: names, counts, kinds of writing; no message text.
  const sent = JSON.parse(seen.find((x) => x.path === "/v1/plan-review")!.body);
  expect(Object.keys(sent).sort()).toEqual(
    ["known", "links", "min_known", "min_questioned", "phrase", "questioned", "source"].sort(),
  );
  expect(sent.source).toBe("proposal");
  expect(sent.phrase).toBe(true);
  expect(sent.known).toMatchObject({ file_id: "E1", account: "wrenfield", n_messages: 412, writing_register: "irc" });
  expect(sent.questioned).toMatchObject({ file_id: "E1", account: "k_osei", n_messages: 188 });
  expect(Object.keys(sent.known).sort()).toEqual(
    [
      "account",
      "file_accounts",
      "file_excluded",
      "file_id",
      "file_n_messages",
      "file_name",
      "first_message_date",
      "last_message_date",
      "n_messages",
      "register_checked",
      "writing_register",
    ].sort(),
  );

  // Approving with warnings still only fills the question; the question shows them too.
  await result.getByRole("button", { name: "Approve", exact: true }).click();
  const question = page.locator("section[aria-labelledby='q-title']");
  await expect(question.getByTestId("review-warning")).toContainText("Automatic check: Both sides come from the same file (E1)");
  // A visible lead: no second, screen-reader-only prefix.
  await expect(question.getByTestId("review-warning")).not.toContainText("does not block:");
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeEnabled();
  expect(seen.some((x) => x.path === "/v1/comparisons")).toBe(false);
});

test("review: assistant-worded warnings are labelled; Edit reviews the edited pair without the assistant", async ({ page }) => {
  const seen = await mockApi(page, (r, route) => {
    if (r.path === "/v1/plan") return json(route, PROPOSAL);
    if (r.path === "/v1/plan-review") {
      const b = JSON.parse(r.body);
      return json(route, b.phrase ? review([SAME_FILE], "assistant") : review([]));
    }
    return undefined;
  });
  await page.goto("/mock/workspace");
  const box = page.getByLabel("Describe the question in your own words");
  await box.fill("compare k_osei and wrenfield");
  await box.press("Enter");
  const result = page.getByTestId("agent-result");
  await expect(result.getByText(/Ordered and reworded by the local assistant/)).toBeVisible();

  await result.getByRole("button", { name: "Edit" }).click();
  await page.getByLabel("Questioned writing", { exact: true }).selectOption({ label: "pip, in E1 harbor-crew.json (8 messages)" });
  await expect(result.getByText("None of the fixed pre-compare checks fired. This is not a check of the writing.")).toBeVisible();
  const reviews = seen.filter((x) => x.path === "/v1/plan-review").map((x) => JSON.parse(x.body));
  expect(reviews.at(-1).phrase).toBe(false);
  expect(reviews.at(-1).questioned.account).toBe("pip");
});

test("review: a pair chosen by hand shows warnings in the checks without blocking Compare", async ({ page }) => {
  const seen = await mockApi(page, (r, route) => {
    if (r.path === "/v1/plan-review") return json(route, review([SAME_FILE, TIME_GAP]));
    return undefined;
  });
  await page.goto("/mock/workspace");
  await page.getByRole("button", { name: "Use wrenfield as known writing" }).click();
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  const question = page.locator("section[aria-labelledby='q-title']");
  const items = question.getByTestId("review-warning");
  await expect(items).toHaveCount(2);
  await expect(items.nth(0)).toContainText("Automatic check: Both sides come from the same file (E1)");
  await expect(items.nth(1)).toContainText("about 27 months apart");
  await expect(question.getByRole("status").filter({ hasText: "automatic check" })).toHaveText("2 automatic checks flagged");
  // Hollow dot (weigh it), not the problem diamond; Compare stays enabled.
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeEnabled();
  await expect(page.getByText(/Fix the/)).toHaveCount(0);
  const sent = JSON.parse(seen.find((x) => x.path === "/v1/plan-review")!.body);
  expect(sent.source).toBe("question");
  expect(sent.phrase).toBe(false);
  expect(sent.case_id).toBeUndefined();
});

test("review: service off says the checks didn't run and changes nothing", async ({ page }) => {
  await mockApi(page);
  await page.goto("/mock/workspace");
  await page.getByRole("button", { name: "Use wrenfield as known writing" }).click();
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  await expect(page.getByRole("button", { name: "Compare", exact: true })).toBeEnabled();
  await expect(page.getByTestId("review-warning")).toHaveCount(0);
  const question = page.locator("section[aria-labelledby='q-title']");
  const unavailable = "Automatic checks didn’t run: the Ryuzaki service isn’t available.";
  await expect(question.getByTestId("review-state")).toHaveText(unavailable);
  await expect(question.getByRole("status").filter({ hasText: "Automatic checks" })).toHaveText(unavailable);
});

test("review: while the checks run the question says so", async ({ page }) => {
  let release: () => void = () => undefined;
  const held = new Promise<void>((r) => (release = r));
  await mockApi(page, (r, route) => {
    if (r.path === "/v1/plan-review") return held.then(() => json(route, review([])));
    return undefined;
  });
  await page.goto("/mock/workspace");
  await page.getByRole("button", { name: "Use wrenfield as known writing" }).click();
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  const question = page.locator("section[aria-labelledby='q-title']");
  await expect(question.getByTestId("review-state")).toHaveText("Running the automatic checks…");
  release();
  await expect(question.getByTestId("review-state")).toHaveCount(0);
  await expect(question.getByRole("status").filter({ hasText: "automatic checks" })).toHaveText("No automatic checks flagged");
});

// --- Saved case: the review is sent with the case id and shows in the history ---------------

function gate(n: number) {
  return { status: "detected", writing_register: "sms", supported: true, reason: null, gate_score: 0.9, gate_score_semantics: "uncalibrated_classifier_output", n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" };
}

function preview(sha: string, speaker: string, n: number, first: string, last: string, excluded: Record<string, number> = {}) {
  return {
    format: "whatsapp", parser_version: "t", sha256: sha.repeat(32), n_bytes: 900, n_messages: n, n_unparsed_lines: 0,
    excluded_reason_counts: excluded,
    speakers: [{ speaker, n_messages: n, n_tokens: 100, first_message_utc: first, last_message_utc: last, register_check: gate(n) }],
    register_check: gate(n), warnings: [],
  };
}

const SAVED = {
  case_id: CASE_ID,
  name: "Synthetic review case",
  created_at: "2026-11-29T12:00:00Z",
  updated_at: "2026-11-29T12:02:00Z",
  retention_days: 30,
  delete_after: "2026-12-29T12:00:00Z",
  n_files: 2,
  choices: { known: { file_id: "E1", account: "Dee" }, questioned: { file_id: "E2", account: "M" } },
  notes: "",
  links: [],
  files: [
    { file_id: "E1", filename: "dee-texts.txt", added_at: "2026-11-29T12:00:00Z", preview: preview("cd", "Dee", 40, "2020-01-02T10:00:00Z", "2020-03-01T10:00:00Z") },
    { file_id: "E2", filename: "unknown-sender.txt", added_at: "2026-11-29T12:01:00Z", preview: preview("ef", "M", 12, "2023-04-01T10:00:00Z", "2023-05-01T10:00:00Z", { quote: 9 }) },
  ],
};

const HISTORY = {
  case_id: CASE_ID,
  audit_persistent: false,
  events: [
    { seq: 0, time: "2026-11-29T12:00:00Z", event: "case_created", entry_sha256: "0".repeat(64), retention_days: 30, delete_after: "2026-12-29T12:00:00Z" },
    { seq: 1, time: "2026-11-29T12:03:00Z", event: "plan_reviewed", entry_sha256: "1".repeat(64), reviewed: "question", known_file_id: "E1", questioned_file_id: "E2", warning_ids: ["time_gap", "ai_era"] },
    { seq: 2, time: "2026-11-29T12:04:00Z", event: "plan_reviewed", entry_sha256: "2".repeat(64), reviewed: "proposal", known_file_id: "E1", questioned_file_id: "E2", warning_ids: [] },
  ],
};

test("review: on a saved case the review carries the case id, dates and cleaning counts, and shows in the history", async ({ page }) => {
  const seen = await mockApi(page, (r, route) => {
    if (r.method === "GET" && r.path === "/v1/cases") return json(route, { cases: [] });
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return json(route, SAVED);
    if (r.path.startsWith(`/v1/cases/${CASE_ID}/files/`))
      return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic bytes" });
    if (r.path === `/v1/cases/${CASE_ID}/history`) return json(route, HISTORY);
    if (r.path === "/v1/plan-review") return json(route, review([TIME_GAP]));
    return undefined;
  });
  await page.goto(`/mock/workspace?case=${CASE_ID}`);
  await expect(page.getByText("Opened “Synthetic review case”.")).toBeVisible();
  await expect(page.locator("section[aria-labelledby='q-title']").getByTestId("review-warning")).toContainText("27 months");

  const sent = seen.filter((x) => x.path === "/v1/plan-review").map((x) => JSON.parse(x.body));
  const last = sent.at(-1);
  expect(last.case_id).toBe(CASE_ID);
  expect(last.source).toBe("question");
  expect(last.known).toMatchObject({ file_id: "E1", account: "Dee", first_message_date: "2020-01-02", last_message_date: "2020-03-01", writing_register: "sms", register_checked: true });
  expect(last.questioned).toMatchObject({ file_id: "E2", account: "M", n_messages: 12, file_n_messages: 12, file_excluded: { quote: 9 } });
  // One review per distinct request: re-rendering doesn't record the same review again.
  const bodies = seen.filter((x) => x.path === "/v1/plan-review").map((x) => x.body);
  expect(new Set(bodies).size).toBe(bodies.length);

  await page.getByRole("region", { name: "Saved case" }).getByRole("button", { name: "Case history" }).click();
  const items = page.getByRole("region", { name: "Case history" }).getByRole("listitem");
  await expect(items.nth(1)).toContainText(
    "Automatic checks ran on the question (questioned writing in E2, known writing in E1): 2 warnings, long time between the sides; only one side after AI assistants",
  );
  await expect(items.nth(2)).toContainText("Automatic checks ran on the assistant’s proposal (questioned writing in E2, known writing in E1): no warnings");
});
