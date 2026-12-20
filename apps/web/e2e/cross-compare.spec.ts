import { expect, test, type Page } from "@playwright/test";

// Cross-compare against mocked /v1 routes. All names are synthetic.
const CASE_ID = "0123456789abcdef0123456789abcdef";
const verdict = { kind: "irc", score: 0.9, status: "ok" };
const sp = (speaker: string, n: number) => ({ speaker, n_messages: n, n_tokens: n * 10, register_check: verdict });
const preview = (format: string, speakers: ReturnType<typeof sp>[]) => ({
  format,
  parser_version: "t",
  sha256: "ab".repeat(32),
  n_bytes: 900,
  n_messages: 90,
  n_unparsed_lines: 0,
  excluded_reason_counts: {},
  speakers,
  register_check: verdict,
  warnings: [],
});
const FILES = [
  { file_id: "E1", filename: "tips.json", added_at: "2026-12-01T00:00:00Z", tags: [], preview: preview("telegram", [sp("Anon Q", 40), sp("Quiet Q", 30)]) },
  { file_id: "E2", filename: "crew.json", added_at: "2026-12-01T00:00:00Z", tags: [], preview: preview("discord", [sp("Cand A", 50), sp("Cand B", 45), sp("Tiny", 2)]) },
];
const CASE = {
  case_id: CASE_ID, name: "Synthetic inquiry", description: "", created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
  retention_days: 30, delete_after: "2026-12-31T00:00:00Z", n_files: 2, n_comparisons: 0, n_links: 0,
  choices: { known: null, questioned: null }, notes: "", notes_revision: 0, links: [], files: FILES, comparisons: [],
};
const acct = (side: string, account: string, n: number, usable = true) => ({ side, account, n_messages: n, usable, reason: usable ? null : "insufficient_input" });
type Pair = ReturnType<typeof pair>;
const pair = (
  questioned: string, candidate: string, decision: string, llr: number | null, sim: number,
  population: string | null = "synthetic population", reason: string | null = decision === "INCONCLUSIVE" ? "evidence_between_thresholds" : null,
) => ({
  questioned, candidate, decision, abstention_reason: reason,
  log10_likelihood_ratio: llr, calibration_population: population, similarity: sim, n_questioned: 40, n_candidate: 50,
});

function response(all: boolean, planned: boolean, nPairs?: number, many = false, custom?: Pair[]) {
  const accounts = [
    acct("questioned", "Anon Q", 40),
    ...(all ? [acct("questioned", "Quiet Q", 30)] : []),
    acct("candidate", "Cand A", 50), acct("candidate", "Cand B", 45), acct("candidate", "Tiny", 2, false),
  ];
  const pairs = all
    ? [pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95), pair("Quiet Q", "Cand A", "INCONCLUSIVE", 0.2, 0.8), pair("Anon Q", "Cand A", "INCONSISTENT", -1.5, 0.7), pair("Quiet Q", "Cand B", "INCONSISTENT", -2.5, 0.6)]
    : [pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95), pair("Anon Q", "Cand A", "INCONSISTENT", -1.5, 0.7)];
  if (custom) pairs.splice(0, pairs.length, ...custom);
  if (many && !all) for (let i = 0; i < 12; i++) pairs.push(pair("Anon Q", `Extra ${i}`, "INCONCLUSIVE", 0.1, 0.5 - i / 100));
  return {
    mode: all ? "all_vs_all" : "one_vs_all", model_profile: "luar", model_version: "v", is_mock: false, accounts,
    n_pairs: nPairs ?? pairs.length, n_messages_to_read: 135, max_pairs: 2500, planned_only: planned,
    pairs: planned ? [] : pairs, elapsed_ms: planned ? null : 1200, encoder_cache: null,
  };
}

async function mockApi(page: Page, opts: { tooMany?: boolean; many?: boolean; pairs?: Pair[] } = {}) {
  const sent: Record<string, unknown>[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const ok = (d: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(d) });
    if (path === "/v1/models") return ok({ models: [{ model_profile: "luar", model_version: "v", is_mock: false, description: "", score_semantics: "uncalibrated_similarity", calibrated: true, calibration_population: null }] });
    if (path === "/v1/cases") return ok({ cases: [{ case_id: CASE_ID, name: "Synthetic inquiry" }] });
    if (path === `/v1/cases/${CASE_ID}`) return ok(CASE);
    if (path === `/v1/cases/${CASE_ID}/cross-compare`) {
      const body = JSON.parse(req.postData() ?? "{}");
      sent.push(body);
      const all = !("account" in body);
      return ok(response(all, body.plan_only, opts.tooMany && all ? 9999 : undefined, opts.many, opts.pairs));
    }
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  return sent;
}

/** Identity, ranking and categorical-verdict wording that Cross-compare must never show. */
const FORBIDDEN = [
  /more likely/i, /top match/i, /closest to/i, /best match/i, /strongest/i, /most alike/i, /rank in/i,
  /\bSupports\b/, /\bInconsistent\b/, /\bInconclusive\b/, /probability that/i,
];

async function expectNoIdentityLanguage(page: Page) {
  const text = await page.locator("#main").innerText();
  for (const re of FORBIDDEN) expect(text, `forbidden wording ${re}`).not.toMatch(re);
}

/** Client navigation (the shell's case switcher and links use the Next router). */
const pushUrl = (page: Page, url: string) =>
  page.evaluate((u) => (window as unknown as { next: { router: { push: (h: string) => void } } }).next.router.push(u), url);

test("one account against a file: plan, run, exploratory list with LR wording, bench hand-off", async ({ page }) => {
  const sent = await mockApi(page);
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await expect(page.getByRole("heading", { name: "Cross-compare" })).toBeVisible();
  await expect(page.getByText("1 left out: too few messages")).toBeVisible();
  await expect(page.locator("p", { hasText: "pairs" }).first()).toContainText("1 × 2 accounts");
  await page.getByRole("button", { name: "Run" }).click();
  const list = page.getByRole("region", { name: /against every account/ });
  await expect(list.getByRole("heading", { level: 2 })).toContainText("Exploratory");
  await expect(list.getByRole("heading", { name: "Reference population: synthetic population" })).toBeVisible();
  const rows = page.locator("tr[data-pair]");
  await expect(rows).toHaveCount(2);
  // Positive: 10^2.6 ≈ 398, ENFSI "moderately strong", for the same writer, population named.
  await expect(rows.nth(0)).toContainText("Cand B");
  await expect(rows.nth(0)).toContainText("Moderately strong support for the same writer over a different writer from synthetic population");
  // Negative: 10^1.5 ≈ 32, "moderate", for a different writer.
  await expect(rows.nth(1)).toContainText("Moderate support for a different writer from synthetic population over the same writer");
  for (const i of [0, 1]) await expect(rows.nth(i)).toContainText("exploratory");
  await expect(list.getByRole("columnheader", { name: "Uncalibrated similarity" }).first()).toBeAttached();
  await expect(rows.nth(0)).toContainText("0.95");
  await expectNoIdentityLanguage(page);
  const href = await rows.nth(0).getByRole("link", { name: "Open as Compare draft" }).getAttribute("href");
  expect(href).toBe(`/case/${CASE_ID}/compare?q=${encodeURIComponent("E1:Anon Q")}&k=${encodeURIComponent("E2:Cand B")}`);
  // Changing a picker afterwards doesn't re-point the result at other files.
  await page.getByLabel("Compare against", { exact: true }).selectOption("E1");
  expect(await rows.nth(0).getByRole("link", { name: "Open as Compare draft" }).getAttribute("href")).toBe(href);
  const run = sent.find((b) => b.plan_only === false);
  expect(run).toMatchObject({ questioned_file_id: "E1", candidates_file_id: "E2", account: "Anon Q", model_profile: "luar" });
  await expect(page.getByText("Exploratory screening, not a finding.")).toBeVisible();
});

test("every account: matrix in file order, nothing preselected, a square opens its detail", async ({ page }) => {
  const sent = await mockApi(page);
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await expect(page.getByText("2 × 2 accounts")).toBeVisible();
  await page.getByRole("button", { name: "Run" }).click();
  await expect(page.getByRole("heading", { name: /All against all/ })).toContainText("Exploratory");
  const cells = page.locator("table button");
  await expect(cells).toHaveCount(4);
  // Rows keep file order (Anon Q, Quiet Q), not score order.
  await expect(page.locator("tbody th")).toHaveText(["Anon Q", "Quiet Q"]);
  // Nothing is preselected: there is no "top match".
  // A pair opens in the shell's inspector.
  const detail = page.getByRole("complementary", { name: "Inspector" });
  await expect(page.locator('aside[aria-label="Inspector"]')).toBeHidden();
  // Every square is labelled exploratory and named by its LR wording, not a verdict.
  for (const c of await cells.all()) await expect(c).toHaveAttribute("aria-label", /\(exploratory\): /);
  await page.getByRole("button", { name: /^Quiet Q against Cand B/ }).click();
  await expect(detail).toContainText("Quiet Q");
  await expect(detail).toContainText("Exploratory");
  await expect(detail).toContainText("support for the proposition that a different person from synthetic population wrote the questioned side");
  await page.getByRole("button", { name: "Uncalibrated similarity" }).click();
  await expect(page.getByText(/uncalibrated similarity, 0\.60 to 0\.95/)).toBeVisible();
  await expectNoIdentityLanguage(page);
  expect(sent.filter((b) => b.plan_only === false).every((b) => !("account" in b))).toBe(true);
});

test("too many pairs: run is disabled with a reason", async ({ page }) => {
  await mockApi(page, { tooMany: true });
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await expect(page.getByText("More than 2,500 pairs: pick one account.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run" })).toBeDisabled();
});

test("matrix detail: positive and neutral states in words with population, bench hand-off", async ({ page }) => {
  await mockApi(page);
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await page.getByRole("button", { name: "Run" }).click();
  // A pair opens in the shell's inspector.
  const detail = page.getByRole("complementary", { name: "Inspector" });
  await page.getByRole("button", { name: /^Anon Q against Cand B/ }).click();
  // 10^2.6 ≈ 398: a ratio for the proposition it favours, never a probability.
  await expect(detail).toContainText("398 : 1");
  await expect(detail).toContainText("for the same writer");
  await expect(detail).toContainText(
    "The findings provide moderately strong support for the proposition that the same person wrote both sides, rather than that a different person from synthetic population wrote the questioned side.",
  );
  await expect(detail).toContainText("Reference population: synthetic population.");
  await expect(detail).toContainText("Uncalibrated similarity");
  await expect(detail).toContainText("not a probability");
  await expect(detail.getByRole("link", { name: "Open as Compare draft" })).toHaveAttribute(
    "href",
    `/case/${CASE_ID}/compare?q=${encodeURIComponent("E1:Anon Q")}&k=${encodeURIComponent("E2:Cand B")}`,
  );
  // Neutral: log10 LR 0.2 (LR ≈ 1.6) favours neither; the decision-only reason is not shown.
  await page.getByRole("button", { name: "Quiet Q against Cand A (exploratory): Favours neither proposition (reference: synthetic population)" }).click();
  await expect(detail).toContainText("The findings do not support one proposition over the other.");
  await expect(detail).toContainText("1.6 : 1");
  await expect(detail).toContainText("too close to 1 to favour either");
  await expect(detail).not.toContainText("between the thresholds");
  // The old leaderboard of supporting pairs is gone.
  await expect(page.getByRole("heading", { name: /common writer/ })).toHaveCount(0);
  await expectNoIdentityLanguage(page);
});

test("mixed reference populations and unavailable ratios: grouped, never ranked across populations", async ({ page }) => {
  await mockApi(page, {
    pairs: [
      pair("Anon Q", "Cand A", "SUPPORTS", 3.2, 0.7, "forum validation authors"),
      pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95, "IRC validation authors"),
      pair("Anon Q", "Cand C", "INCONCLUSIVE", null, 0.9, null, "no_calibration_population"),
      pair("Anon Q", "Cand D", "INCONCLUSIVE", 1.0, 0.8, null, null),
      pair("Anon Q", "Cand E", "INCONSISTENT", -0.1, 0.5, "IRC validation authors"),
    ],
  });
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByRole("button", { name: "Run" }).click();
  await expect(page.getByRole("note")).toContainText(
    "These pairs use 2 reference populations (forum validation authors; IRC validation authors). Likelihood ratios from different populations are not comparable",
  );
  await expect(page.locator("section h3")).toHaveText([
    "Reference population: forum validation authors",
    "Reference population: IRC validation authors",
    "No likelihood ratio",
  ]);
  const group = (name: string) => page.locator("div", { has: page.getByRole("heading", { name, exact: true }) }).last();
  const forum = group("Reference population: forum validation authors");
  await expect(forum.locator("tr[data-pair]")).toHaveCount(1);
  await expect(forum).toContainText("Strong support for the same writer over a different writer from forum validation authors");
  const irc = group("Reference population: IRC validation authors");
  await expect(irc.locator("tr[data-pair]")).toHaveCount(2);
  await expect(irc.locator("tr[data-pair]").nth(0)).toContainText("over a different writer from IRC validation authors");
  await expect(irc.locator("tr[data-pair]").nth(1)).toContainText("Favours neither proposition (reference: IRC validation authors)");
  const none = group("No likelihood ratio");
  await expect(none.locator("tr[data-pair]")).toHaveCount(2);
  await expect(none.locator("tr[data-pair]").nth(0)).toContainText("No likelihood ratio: no calibration for this writing");
  // An LR without a named reference population is not shown as a ratio.
  await expect(none.locator("tr[data-pair]").nth(1)).toContainText("No likelihood ratio: no reference population recorded");
  for (const li of await page.locator("tr[data-pair]").all()) {
    await expect(li).toContainText("exploratory");
    await expect(li.getByRole("link", { name: "Open as Compare draft" })).toBeVisible();
  }
  await expectNoIdentityLanguage(page);
});

test("matrix with mixed populations and an unavailable ratio", async ({ page }) => {
  await mockApi(page, {
    pairs: [
      pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95, "IRC validation authors"),
      pair("Quiet Q", "Cand A", "INCONSISTENT", -2.2, 0.6, "forum validation authors"),
      pair("Anon Q", "Cand A", "INCONCLUSIVE", null, 0.7, null, "possible_ai_assisted_text"),
      pair("Quiet Q", "Cand B", "INCONCLUSIVE", 0.1, 0.65, "IRC validation authors"),
    ],
  });
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await page.getByRole("button", { name: "Run" }).click();
  await expect(page.getByRole("note")).toContainText("2 reference populations");
  // A pair opens in the shell's inspector.
  const detail = page.getByRole("complementary", { name: "Inspector" });
  await page.getByRole("button", { name: "Anon Q against Cand A (exploratory): No likelihood ratio: possible AI text" }).click();
  await expect(detail).toContainText("No likelihood ratio for this pair.");
  await expect(detail).toContainText("Why: possible AI text");
  await expect(detail).not.toContainText("Reference population:");
  await page.getByRole("button", { name: /^Quiet Q against Cand A/ }).click();
  await expect(detail).toContainText(
    "moderately strong support for the proposition that a different person from forum validation authors wrote the questioned side",
  );
  await expect(detail).toContainText("158 : 1");
  await expect(detail).toContainText("for a different writer");
  await expect(detail).toContainText("Reference population: forum validation authors.");
  await expectNoIdentityLanguage(page);
});

test("ranked list shows 12, then all on request", async ({ page }) => {
  await mockApi(page, { many: true });
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByRole("button", { name: "Run" }).click();
  const rows = page.locator("tr[data-pair]");
  await expect(rows).toHaveCount(12);
  await page.getByRole("button", { name: "Show all 14" }).click();
  await expect(rows).toHaveCount(14);
});

test("T02: a screened pair goes to the bench as an opaque reference, never by name", async ({ page }) => {
  const ref = `${"5".repeat(32)}.0.1`;
  await mockApi(page, { pairs: [{ ...pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95), pair_ref: ref } as Pair] });
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByRole("button", { name: "Run" }).click();
  const href = await page.locator("tr[data-pair]").first().getByRole("link", { name: "Open as Compare draft" }).getAttribute("href");
  expect(href).toBe(`/case/${CASE_ID}/compare?pair=${encodeURIComponent(ref)}`);
  expect(href).not.toContain("Cand");
});

// ---- Review round 2 (G4): a screen belongs to its case; a failed model lookup says so ----
test("G4: a screen that finishes after the case changes is dropped; Bench links name the result's case", async ({ page }) => {
  const CASE_2 = "fedcba9876543210fedcba9876543210";
  const refA = `${"5".repeat(32)}.0.1`;
  const refB = `${"6".repeat(32)}.0.1`;
  await mockApi(page);
  await page.route("**/v1/cases", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ cases: [{ case_id: CASE_ID, name: "Synthetic inquiry" }, { case_id: CASE_2, name: "Second inquiry" }] }),
    }),
  );
  await page.route(`**/v1/cases/${CASE_2}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...CASE, case_id: CASE_2, name: "Second inquiry" }) }),
  );
  const screen = (ref: string) => ({ ...response(false, false), pairs: [{ ...pair("Anon Q", "Cand B", "SUPPORTS", 2.6, 0.95), pair_ref: ref }] });
  await page.route(`**/v1/cases/${CASE_2}/cross-compare`, (route) => {
    const body = JSON.parse(route.request().postData() ?? "{}");
    const out = body.plan_only ? response(false, true) : screen(refB);
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(out) });
  });
  // Case 1's screen is held until the examiner has switched to case 2.
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  await page.route(`**/v1/cases/${CASE_ID}/cross-compare`, async (route) => {
    const body = JSON.parse(route.request().postData() ?? "{}");
    if (body.plan_only) return route.fallback();
    await held;
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(screen(refA)) });
  });

  await page.goto(`/case/${CASE_ID}/cross-compare`);
  const run = page.getByRole("button", { name: "Run" });
  await expect(page.getByText("1 × 2 accounts")).toBeVisible();
  await run.click();
  await expect(page.getByLabel("Comparing")).toBeVisible();
  // The case comes from the shell (its switcher navigates): move to case 2 on the client.
  await pushUrl(page, `/case/${CASE_2}/cross-compare`);
  await expect(page).toHaveURL(`/case/${CASE_2}/cross-compare`);
  await expect(page.getByText("1 × 2 accounts")).toBeVisible();
  const late = page.waitForResponse((r) => new URL(r.url()).pathname === `/v1/cases/${CASE_ID}/cross-compare`);
  release();
  await late;
  // Let the late response land, then check nothing of case 1's screen is shown under case 2.
  await page.evaluate(() => new Promise((r) => setTimeout(r, 300)));
  await expect(page.getByRole("link", { name: "Open as Compare draft" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /against every account/ })).toHaveCount(0);
  await expect(run).toBeEnabled();
  // Case 2's own screen links to case 2 with its own reference.
  await run.click();
  const href = await page.locator("tr[data-pair]").first().getByRole("link", { name: "Open as Compare draft" }).getAttribute("href");
  expect(href).toBe(`/case/${CASE_2}/compare?pair=${encodeURIComponent(refB)}`);
});

test("G4: a failed model lookup is shown with a retry instead of counting forever", async ({ page }) => {
  await mockApi(page);
  let lookups = 0;
  await page.route("**/v1/models", (route) => {
    if (lookups++ === 0) return route.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ code: "unavailable", message: "x" }) });
    return route.fallback();
  });
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  const failed = page.getByRole("alert").filter({ hasText: "Could not load the comparison models." });
  await expect(failed).toHaveText("Could not load the comparison models. Is the Ryuzaki service running?");
  await expect(page.getByText("Counting…")).toHaveCount(0);
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(failed).toHaveCount(0);
  await expect(page.getByText("1 × 2 accounts")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run" })).toBeEnabled();
  expect(lookups).toBe(2);
});

// ---- Review round 3 (G4) ----

test("G4: client and history navigation between two case URLs moves Cross-compare to that case", async ({ page }) => {
  const CASE_2 = "fedcba9876543210fedcba9876543210";
  await mockApi(page);
  await page.route("**/v1/cases", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ cases: [{ case_id: CASE_ID, name: "Synthetic inquiry" }, { case_id: CASE_2, name: "Second inquiry" }] }),
    }),
  );
  const files2 = [{ ...FILES[0]!, preview: preview("telegram", [sp("Second Q", 40)]) }, FILES[1]!];
  await page.route(`**/v1/cases/${CASE_2}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...CASE, case_id: CASE_2, name: "Second inquiry", files: files2 }) }),
  );
  const planned: string[] = [];
  await page.route(/\/v1\/cases\/[0-9a-f]{32}\/cross-compare$/, (route) => {
    const id = new URL(route.request().url()).pathname.split("/")[3] ?? "";
    planned.push(id);
    if (id === CASE_ID) return route.fallback();
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(response(false, true)) });
  });
  const questioned = page.getByRole("option", { name: /^Second Q/ });

  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await expect(page.getByText("1 × 2 accounts")).toBeVisible();

  await pushUrl(page, `/search?case=${CASE_2}`);
  await expect(page).toHaveURL(`/case/${CASE_2}/cross-compare`);
  await expect(questioned.first()).toBeAttached();
  await expect.poll(() => planned.at(-1)).toBe(CASE_2);

  await page.goBack();
  await expect(page).toHaveURL(`/case/${CASE_ID}/cross-compare`);
  await expect(questioned).toHaveCount(0);
  await expect.poll(() => planned.at(-1)).toBe(CASE_ID);
});

test("G4: a finite likelihood ratio beyond float range is never shown as infinite in the matrix", async ({ page }) => {
  await mockApi(page, {
    pairs: [pair("Anon Q", "Cand A", "SUPPORTS", 400, 0.9), pair("Quiet Q", "Cand B", "INCONSISTENT", -400, 0.4)],
  });
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  await page.getByLabel("Account", { exact: true }).selectOption({ label: "Every account (all against all)" });
  await page.getByRole("button", { name: "Run" }).click();
  // A pair opens in the shell's inspector.
  const detail = page.getByRole("complementary", { name: "Inspector" });
  await page.getByRole("button", { name: /^Anon Q against Cand A/ }).click();
  await expect(detail).toContainText("1.0 × 10^400 : 1");
  await expect(detail).toContainText("for the same writer");
  await page.getByRole("button", { name: /^Quiet Q against Cand B/ }).click();
  await expect(detail).toContainText("1.0 × 10^400 : 1");
  await expect(detail).toContainText("for a different writer");
  await expect(page.getByText(/Infinity/)).toHaveCount(0);
});

test("two accounts sharing a display name are two choices, each sent by its exact label", async ({ page }) => {
  // fix-native-account-keys: the API names same-name accounts (different native ids) with an id suffix.
  const sent = await mockApi(page);
  const twins = [
    { ...sp("Sam Synth (id …1001)", 40), identity_basis: "native_id" },
    { ...sp("Sam Synth (id …2002)", 30), identity_basis: "native_id" },
  ];
  const files = [{ ...FILES[0]!, preview: preview("telegram", twins) }, FILES[1]!];
  await page.route(`**/v1/cases/${CASE_ID}`, (route) =>
    route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ...CASE, files }) }),
  );
  await page.goto(`/case/${CASE_ID}/cross-compare`);
  const account = page.getByLabel("Account", { exact: true });
  await expect(account.getByRole("option", { name: /^Sam Synth \(id …1001\)/ })).toBeAttached();
  await expect(account.getByRole("option", { name: /^Sam Synth \(id …2002\)/ })).toBeAttached();
  await expect(account.getByRole("option", { name: /^Sam Synth ·/ })).toHaveCount(0);
  await account.selectOption("Sam Synth (id …2002)");
  await expect.poll(() => sent.some((b) => b.account === "Sam Synth (id …2002)")).toBe(true);
});

