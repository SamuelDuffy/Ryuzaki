import { expect, test, type Page, type Route } from "@playwright/test";

// Blind review of tags (F10), case notes (F3) and pooling (F6b), 2026-12-01: one test per fix.
// Mocked /v1 routes; all names, files, tags and notes are synthetic.

const CASE_ID = "abcdefabcdefabcdefabcdefabcdef12";
const VERSION = "profile-luar:profile-luar-test:luar@x";

function gate(n: number) {
  return { status: "detected", writing_register: "sms", supported: true, reason: null, gate_score: 0.9, gate_score_semantics: "uncalibrated_classifier_output", n_messages: n, min_messages: 5, model_profile: "luar", gate_version: "register-gate-1" };
}
function preview(sha: string, speaker: string, n: number) {
  return { format: "whatsapp", parser_version: "t", sha256: sha.repeat(32), n_bytes: 900, n_messages: n, n_unparsed_lines: 0, excluded_reason_counts: {}, speakers: [{ speaker, n_messages: n, n_tokens: 100, register_check: gate(n) }], register_check: gate(n), warnings: [] };
}

const rate = (numerator: number, denominator: number) => ({ value: numerator / denominator, ci_lower: null, ci_upper: null, numerator, denominator });
const outcome = (n_authors: number) => ({ n_authors, n_pairs: 20, supports: rate(10, 20), inconclusive: rate(6, 20), inconsistent: rate(4, 20), misleading_lr: rate(2, 20) });

type Case = Record<string, unknown> & { notes: string; notes_revision: number };
type Seen = { method: string; path: string; body: string };

function startCase(over: Partial<Case> = {}): Case {
  return {
    case_id: CASE_ID,
    name: "Synthetic inquiry",
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:02:00Z",
    retention_days: 30,
    delete_after: "2026-12-29T12:00:00Z",
    n_files: 3,
    choices: { known: { file_id: "E1", account: "Dee" }, questioned: { file_id: "E2", account: "M" } },
    links: [{ a: { file_id: "E1", account: "Dee" }, b: { file_id: "E3", account: "dee_2" }, source: "suggestion", basis: "account_names", basis_note: null }],
    files: [
      { file_id: "E1", filename: "dee-texts.txt", added_at: "2026-11-29T12:00:00Z", preview: preview("cd", "Dee", 40), tags: ["seized phone"] },
      { file_id: "E2", filename: "unknown-sender.txt", added_at: "2026-11-29T12:01:00Z", preview: preview("ef", "M", 12), tags: [] },
      { file_id: "E3", filename: "dee-alias.txt", added_at: "2026-11-29T12:02:00Z", preview: preview("ab", "dee_2", 30), tags: [] },
    ],
    notes: "Synthetic note.",
    notes_revision: 1,
    notes_saved_at: "2026-11-30T09:15:00Z",
    ...over,
  };
}

/** A mocked service holding one case. `server.current` can be changed as "another tab". */
async function mockApi(page: Page, server: { current: Case }) {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route: Route) => {
    const req = route.request();
    const r = { method: req.method(), path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (data: unknown, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    if (r.path === "/v1/models")
      return ok({ models: [{ model_profile: "luar", model_version: VERSION, is_mock: false, description: "", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null }] });
    if (r.path === "/v1/models/luar/rules")
      return ok({ model_profile: "luar", model_version: VERSION, registers: { sms: { calibration_population: "synthetic sms", min_known: 10, min_questioned: 5, max_known_used: 50, max_questioned_used: 50, bands: [] } }, unsupported_registers: ["essay"] });
    const cur = server.current;
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [{ ...cur, files: undefined, choices: undefined, notes: undefined }] });
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return ok(cur);
    if (r.method === "PATCH" && r.path === `/v1/cases/${CASE_ID}`) {
      const body = JSON.parse(r.body);
      if ("notes" in body && body.notes !== cur.notes) {
        if (body.notes_base_revision !== undefined && body.notes_base_revision !== cur.notes_revision)
          return ok({ code: "notes_conflict", message: "The case notes were changed in another tab or window after you opened them, so yours were not saved." }, 409);
        server.current = { ...cur, notes: body.notes, notes_revision: cur.notes_revision + 1, notes_saved_at: "2026-11-30T10:00:00Z" };
      }
      if ("known" in body) server.current = { ...server.current, choices: { ...(server.current.choices as object), known: body.known } };
      return ok(server.current);
    }
    if (r.path.startsWith(`/v1/cases/${CASE_ID}/files/`)) return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic bytes" });
    if (r.path === "/v1/plan-review") return ok({ warnings: [], phrasing: null });
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

async function openCase(page: Page) {
  await page.goto(`/workspace?case=${CASE_ID}`);
  await expect(page.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
}

test("notes: Save and Discard by keyboard keep focus in the text box", async ({ page }) => {
  await mockApi(page, { current: startCase() });
  await openCase(page);
  const panel = page.getByRole("region", { name: "Case notes" });
  const box = panel.getByRole("textbox", { name: "Notes" });
  await box.fill("Synthetic note. More.");
  await panel.getByRole("button", { name: "Save notes" }).focus();
  await page.keyboard.press("Enter");
  await expect(panel.getByRole("status")).toHaveText("Notes saved with the case.");
  await expect(box).toBeFocused();

  await box.fill("Synthetic note. Changed again.");
  await panel.getByRole("button", { name: "Discard changes" }).focus();
  await page.keyboard.press("Enter");
  await expect(box).toHaveValue("Synthetic note. More.");
  await expect(box).toBeFocused();
});

test("notes: a save from a stale tab is refused and the text stays unsaved", async ({ page }) => {
  const server = { current: startCase() };
  const seen = await mockApi(page, server);
  await openCase(page);
  const panel = page.getByRole("region", { name: "Case notes" });
  const box = panel.getByRole("textbox", { name: "Notes" });
  // Another tab saves the notes (revision 2) while this one is editing revision 1.
  server.current = { ...server.current, notes: "Other tab's synthetic note.", notes_revision: 2 };
  await box.fill("This tab's synthetic note.");
  await panel.getByRole("button", { name: "Save notes" }).click();
  await expect(panel.getByRole("status")).toContainText("changed in another tab or window");
  await expect(panel.getByText("Unsaved changes")).toBeVisible();
  await expect(box).toHaveValue("This tab's synthetic note.");
  const patch = seen.filter((x) => x.method === "PATCH").map((x) => JSON.parse(x.body));
  expect(patch).toEqual([{ notes: "This tab's synthetic note.", notes_base_revision: 1 }]);
});

test("notes: newer notes from another tab are taken when nothing was typed, never shown as unsaved", async ({ page }) => {
  const server = { current: startCase() };
  const seen = await mockApi(page, server);
  await openCase(page);
  const panel = page.getByRole("region", { name: "Case notes" });
  const box = panel.getByRole("textbox", { name: "Notes" });
  await expect(box).toHaveValue("Synthetic note.");
  // Another tab saves the notes; this tab then saves a choice and gets the case back.
  server.current = { ...server.current, notes: "Other tab's synthetic note.", notes_revision: 2 };
  await page.getByRole("button", { name: /^E3/ }).click();
  await page.getByRole("button", { name: "Use dee_2 as known writing" }).click();
  await expect.poll(() => seen.filter((x) => x.method === "PATCH").length).toBe(1);
  await expect(box).toHaveValue("Other tab's synthetic note.");
  await expect(panel.getByText("Unsaved changes")).toHaveCount(0);
  await expect(panel.getByRole("button", { name: "Save notes" })).toBeDisabled();
  // Nothing was written over the other tab's notes.
  expect(seen.filter((x) => x.method === "PATCH" && "notes" in JSON.parse(x.body))).toHaveLength(0);
});

test("tags: cards say they are your tags; unsafe text is refused with the field marked invalid; field border meets 3:1", async ({ page }) => {
  await mockApi(page, { current: startCase() });
  await openCase(page);
  const pool = page.getByRole("region", { name: "Files in this case" });
  await expect(pool.getByRole("button", { name: /dee-texts\.txt.*Your tags: seized phone\./ })).toBeVisible();

  const field = page.getByRole("combobox", { name: "New tag for E1" });
  await field.fill("abc‮def");
  await field.press("Enter");
  await expect(page.getByRole("alert").filter({ hasText: "control or text-direction characters" })).toBeVisible();
  await expect(field).toHaveAttribute("aria-invalid", "true");
  await expect(field).toHaveAttribute("aria-describedby", "tag-problem-E1 tag-hint-E1");
  await field.fill("abc");
  await expect(field).not.toHaveAttribute("aria-invalid", "true");

  const ratio = await field.evaluate((el) => {
    const rgb = (c: string) => (c.match(/\d+/g) ?? []).slice(0, 3).map(Number);
    const lum = (c: number[]) => {
      const [r = 0, g = 0, b = 0] = c.map((v) => {
        const x = v / 255;
        return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const st = getComputedStyle(el);
    const a = lum(rgb(st.borderTopColor));
    const b = lum(rgb(st.backgroundColor));
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  });
  expect(ratio).toBeGreaterThanOrEqual(3);
});

test("pooling: the choice says a pooled side is outside calibrated conditions, and names-only links are a lead", async ({ page }) => {
  await mockApi(page, { current: startCase() });
  await openCase(page);
  const pool = page.getByTestId("pool-known");
  await expect(pool).toContainText("A link based only on similar names, or with no recorded basis, is a lead");
  await expect(pool).toContainText("Pooled samples are not validated: the score was calibrated on single accounts, so a pooled side is outside its calibrated conditions");
});

test("report: a pooled side is flagged outside calibrated conditions at the score and the validation results", async ({ page }) => {
  const ev = {
    file_a: { sha256: "ab".repeat(32), n_bytes: 900, format: "whatsapp", speaker: "Ana Vale", n_messages_used: 70, pooled_with: [{ sha256: "ce".repeat(32), n_bytes: 500, format: "whatsapp", speaker: "ana.vale", file_id: "E9", link_basis: "case_documents", n_messages_used: 30, n_duplicates_removed: 0 }] },
    file_b: { sha256: "cd".repeat(32), n_bytes: 400, format: "whatsapp", speaker: "M", n_messages_used: 12, pooled_with: [] },
    declared_register: null,
  };
  const quality = { eligible_messages: 70, total_tokens: 700, n_windows: 7, languages: {}, excluded_reason_counts: {}, warnings: [], sufficient: true, n_total_messages: 70, unique_words: null, n_conversations: 1, time_span_seconds: 600 };
  const status = { job_id: "job-pool", status: "COMPLETED", stages_completed: [], model_profile: "luar", model_version: VERSION, created_at: "2026-11-29T10:00:00Z", expires_at: "2026-11-29T11:00:00Z", warnings: [] };
  const report = (pooled: boolean) => ({
    job_id: "job-pool",
    status: "COMPLETED",
    generated_at: "2026-11-29T10:00:00Z",
    deletion_deadline: "2026-11-29T11:00:00Z",
    evidence: pooled ? ev : { ...ev, file_a: { ...ev.file_a, n_messages_used: 40, pooled_with: [] } },
    report_sha256: "ef".repeat(32),
    audit_entry_sha256: "12".repeat(32),
    code_version: "synthetic-code",
    report: {
      schema_version: "1.3",
      decision: "SUPPORTS",
      abstention_reason: null,
      components: [{ name: "luar", version: "x", raw_score: 0.81, score_semantics: "uncalibrated_similarity" }],
      calibrated_score: 0.912,
      log10_likelihood_ratio: 1.4,
      calibration_population: "synthetic sms validation authors",
      quality_a: quality,
      quality_b: { ...quality, eligible_messages: 12, n_total_messages: 12 },
      model_versions: { scorer: VERSION },
      limitations: [],
      case_validation: {
        writing_register: "sms",
        condition_known_messages: 100,
        condition_questioned_messages: 10,
        case_known_messages: 70,
        case_questioned_messages: 12,
        calibration_population: "synthetic sms validation authors",
        validated_run: "synthetic-run",
        same_author: outcome(17),
        different_author: outcome(23),
        cllr: null,
        note: "Synthetic note.",
      },
    },
  });
  let pooled = true;
  await page.route("**/v1/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const ok = (d: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(d) });
    if (path === "/v1/comparisons/job-pool") return ok(status);
    if (path === "/v1/comparisons/job-pool/report") return ok(report(pooled));
    return route.fulfill({ status: 404, body: "{}" });
  });
  await page.goto("/report/job-pool?known=E7&questioned=E8");
  await expect(page.getByTestId("ws-pooled-calibration")).toContainText(
    "Outside calibrated conditions. The calibration was fitted on single accounts, so the calibrated score, the likelihood ratio and the validation results below were not established for a pooled side.",
  );
  await expect(page.getByTestId("ws-calibrated-pooled")).toHaveText(
    "Outside calibrated conditions: the known side was pooled from linked accounts; the calibration was fitted on single accounts.",
  );
  await expect(page.getByTestId("ws-validation-pooled")).toContainText("these validation pairs used one account per side");
  await expect(page.getByTestId("ws-calibrated")).toContainText("0.912 (calibrated on synthetic sms validation authors)");

  // Not pooled: none of it.
  pooled = false;
  await page.reload();
  await expect(page.getByTestId("ws-calibrated")).toContainText("0.912");
  await expect(page.getByTestId("ws-calibrated-pooled")).toHaveCount(0);
  await expect(page.getByTestId("ws-pooled-calibration")).toHaveCount(0);
  await expect(page.getByTestId("ws-validation-pooled")).toHaveCount(0);
});
