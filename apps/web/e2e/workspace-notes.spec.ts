import { expect, test, type Page, type Route } from "@playwright/test";

// Case notes (F3) against mocked /v1 routes. All names, files and notes are synthetic.
const CASE_ID = "abcdefabcdefabcdefabcdefabcdef12";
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

type Case = Record<string, unknown> & { notes: string; notes_revision: number; notes_saved_at: string | null };

function caseBody(over: Partial<Case> = {}): Case {
  return {
    case_id: CASE_ID,
    name: "Synthetic inquiry",
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:02:00Z",
    retention_days: 30,
    delete_after: "2026-12-29T12:00:00Z",
    n_files: 2,
    choices: { known: { file_id: "E1", account: "Dee" }, questioned: { file_id: "E2", account: "M" } },
    links: [],
    files: FILES,
    notes: "",
    notes_revision: 0,
    notes_saved_at: null,
    ...over,
  };
}

type Seen = { method: string; path: string; body: string };

/** Mocked service holding one case. `failSave` makes notes saves fail with a 500. */
async function mockApi(page: Page, start: Case, opts: { failSave?: boolean } = {}) {
  const seen: Seen[] = [];
  let current = start;
  await page.route("**/v1/**", async (route: Route) => {
    const req = route.request();
    const r = { method: req.method(), path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (data: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    if (r.path === "/v1/models")
      return ok({ models: [{ model_profile: "luar", model_version: VERSION, is_mock: false, description: "", score_semantics: "uncalibrated_similarity", calibrated: false, calibration_population: null }] });
    if (r.path === "/v1/models/luar/rules")
      return ok({
        model_profile: "luar",
        model_version: VERSION,
        registers: { sms: { calibration_population: "synthetic sms", min_known: 10, min_questioned: 5, max_known_used: 50, max_questioned_used: 50, bands: [] } },
        unsupported_registers: ["essay"],
      });
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [{ ...current, files: undefined, choices: undefined, notes: undefined }] });
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return ok(current);
    if (r.method === "PATCH" && r.path === `/v1/cases/${CASE_ID}`) {
      if (opts.failSave) return ok({ code: "internal_error", message: "Could not record the audit trail." }, 500);
      const body = JSON.parse(r.body);
      if ("notes" in body && body.notes !== current.notes)
        current = { ...current, notes: body.notes, notes_revision: current.notes_revision + 1, notes_saved_at: "2026-11-30T09:15:00Z" };
      return ok(current);
    }
    if (r.path.startsWith(`/v1/cases/${CASE_ID}/files/`))
      return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic bytes" });
    if (r.path === `/v1/cases/${CASE_ID}/history`)
      return ok({
        case_id: CASE_ID,
        audit_persistent: true,
        events: [
          { seq: 0, time: "2026-11-29T12:00:00Z", event: "case_created", entry_sha256: "0".repeat(64), retention_days: 30, delete_after: "2026-12-29T12:00:00Z" },
          { seq: 1, time: "2026-11-30T09:15:00Z", event: "note_saved", entry_sha256: "1".repeat(64), note_revision: 1, note_length: 42 },
          { seq: 2, time: "2026-11-30T09:20:00Z", event: "note_saved", entry_sha256: "2".repeat(64), note_revision: 2, note_length: 0 },
        ],
      });
    return route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ code: "not_found", message: "Not found." }) });
  });
  return seen;
}

const notesPanel = (page: Page) => page.getByRole("region", { name: "Case notes" });

test("notes: folded when empty; write, save with time, discard, and Compare waits for unsaved notes", async ({ page }) => {
  const seen = await mockApi(page, caseBody());
  // No saved case: no notes panel.
  await page.goto("/workspace");
  await expect(page.getByRole("region", { name: "Saved case" })).toBeVisible();
  await expect(notesPanel(page)).toHaveCount(0);

  await page.goto(`/workspace?case=${CASE_ID}`);
  await expect(page.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  const panel = notesPanel(page);
  const toggle = panel.getByRole("button", { name: "Case notes details" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(panel.getByText("No notes")).toBeVisible();
  await expect(panel.getByRole("textbox", { name: "Notes" })).toHaveCount(0);

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  const box = panel.getByRole("textbox", { name: "Notes" });
  await expect(panel.getByRole("button", { name: "Save notes" })).toBeDisabled();
  await expect(panel.getByText("Not saved yet")).toBeVisible();

  await box.fill("Synthetic note: E2 compared against E1.");
  await expect(panel.getByText("Unsaved changes")).toBeVisible();
  await expect(panel.getByText("39 of 20,000 characters.")).toBeVisible();

  // Compare leaves the page, so it waits until the notes are saved or discarded.
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByText("Your case notes have unsaved changes. Save or discard them, then compare.")).toBeVisible();
  await expect(panel.getByRole("heading", { name: "Case notes" })).toBeFocused();
  expect(seen.some((x) => x.path === "/v1/comparisons")).toBe(false);

  await panel.getByRole("button", { name: "Save notes" }).click();
  await expect(panel.getByRole("status")).toHaveText("Notes saved with the case.");
  const patch = seen.filter((x) => x.method === "PATCH");
  expect(patch.map((x) => JSON.parse(x.body))).toEqual([{ notes: "Synthetic note: E2 compared against E1.", notes_base_revision: 0 }]);
  await expect(panel.getByText("Unsaved changes")).toHaveCount(0);
  await expect(panel.locator("time")).toHaveAttribute("datetime", "2026-11-30T09:15:00Z");
  await expect(panel.getByText(/^Last saved/)).toBeVisible();
  await expect(panel.getByRole("button", { name: "Save notes" })).toBeDisabled();

  // Discard returns to the saved text without writing anything.
  await box.fill("Synthetic note, edited");
  await panel.getByRole("button", { name: "Discard changes" }).click();
  await expect(box).toHaveValue("Synthetic note: E2 compared against E1.");
  await expect(panel.getByRole("status")).toHaveText("Changes discarded. The saved notes are shown.");
  expect(seen.filter((x) => x.method === "PATCH")).toHaveLength(1);

  // Ctrl+S saves from the text box.
  await box.fill("Synthetic note, second save");
  await box.press("Control+s");
  await expect(panel.getByRole("status")).toHaveText("Notes saved with the case.");
  expect(seen.filter((x) => x.method === "PATCH")).toHaveLength(2);

  // Saved notes: reloading the page does not ask.
  let asked = 0;
  page.on("dialog", (d) => {
    asked += 1;
    void d.accept();
  });
  await page.reload();
  await expect(page.getByRole("region", { name: "Saved case" })).toBeVisible();
  expect(asked).toBe(0);
});

test("notes: an opened case with notes shows them unfolded with the save time", async ({ page }) => {
  await mockApi(page, caseBody({ notes: "Synthetic earlier note", notes_revision: 3, notes_saved_at: "2026-11-30T09:15:00Z" }));
  await page.goto(`/workspace?case=${CASE_ID}`);
  const panel = notesPanel(page);
  await expect(panel.getByRole("button", { name: "Case notes details" })).toHaveAttribute("aria-expanded", "true");
  await expect(panel.getByRole("textbox", { name: "Notes" })).toHaveValue("Synthetic earlier note");
  await expect(panel.getByText(/\(saved 3 times\)/)).toBeVisible();
  await expect(panel.locator("time")).toHaveAttribute("datetime", "2026-11-30T09:15:00Z");
  await expect(panel.getByText(/^Saved /)).toBeVisible();
});

test("notes: a failed save says so and keeps the text unsaved", async ({ page }) => {
  await mockApi(page, caseBody(), { failSave: true });
  await page.goto(`/workspace?case=${CASE_ID}`);
  const panel = notesPanel(page);
  await panel.getByRole("button", { name: "Case notes details" }).click();
  await panel.getByRole("textbox", { name: "Notes" }).fill("Synthetic note that will not save");
  await panel.getByRole("button", { name: "Save notes" }).click();
  await expect(panel.getByRole("status")).toHaveText("Could not record the audit trail.");
  await expect(panel.getByText("Unsaved changes")).toBeVisible();
  await expect(panel.getByRole("textbox", { name: "Notes" })).toHaveValue("Synthetic note that will not save");
  await expect(panel.getByRole("button", { name: "Save notes" })).toBeEnabled();
});

test("notes: leaving the page with unsaved notes asks first", async ({ page }) => {
  await mockApi(page, caseBody());
  await page.goto(`/workspace?case=${CASE_ID}`);
  const panel = notesPanel(page);
  await panel.getByRole("button", { name: "Case notes details" }).click();
  await panel.getByRole("textbox", { name: "Notes" }).fill("Synthetic unsaved note");
  const dialog = page.waitForEvent("dialog");
  await page.close({ runBeforeUnload: true });
  const d = await dialog;
  expect(d.type()).toBe("beforeunload");
  await d.dismiss();
});

test("notes: the case history describes note saves by revision and length only", async ({ page }) => {
  await mockApi(page, caseBody());
  await page.goto(`/workspace?case=${CASE_ID}`);
  await page.getByRole("region", { name: "Saved case" }).getByRole("button", { name: "Case history" }).click();
  const items = page.getByRole("region", { name: "Case history" }).getByRole("listitem");
  await expect(items).toHaveCount(3);
  await expect(items.nth(1)).toContainText("You saved the case notes (save 1), 42 characters");
  await expect(items.nth(2)).toContainText("You saved the case notes (save 2), now empty");
});
