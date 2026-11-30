import { expect, test, type Page, type Route } from "@playwright/test";

// F7b field-mapping screen and A4 proposals, against mocked /v1 routes. All names, fields and
// files are synthetic.

const MAPPING = { speaker: "from.name", text: "body", timestamp: "sent", conversation_id: null };

const field = (path: string, kind: string, extra: Record<string, unknown> = {}) => ({
  path,
  kind,
  n_filled: 48,
  fill_rate: 1,
  distinct_rate: null,
  median_chars: null,
  median_words: null,
  ...extra,
});

const STRUCTURE = {
  container: "json_array",
  n_records: 48,
  n_not_records: 0,
  fields: [
    field("body", "text", { distinct_rate: 1, median_chars: 54, median_words: 10 }),
    field("from.name", "text", { distinct_rate: 0.0417, median_chars: 11, median_words: 2 }),
    field("sent", "timestamp", { distinct_rate: 1 }),
    field("id", "number", { distinct_rate: 1 }),
  ],
  n_fields_hidden: 0,
  sample_rows: [
    {
      body: { kind: "text", chars: 54, words: 10, items: null },
      "from.name": { kind: "text", chars: 11, words: 2, items: null },
      sent: { kind: "timestamp", chars: null, words: null, items: null },
      id: { kind: "number", chars: null, words: null, items: null },
    },
  ],
  redaction: "No values from the file.",
};

const VERDICT = {
  status: "detected",
  writing_register: "forum",
  supported: true,
  reason: null,
  gate_score: 0.9,
  gate_score_semantics: "uncalibrated_classifier_output",
  n_messages: 48,
  min_messages: 5,
  model_profile: "luar",
  gate_version: "t",
};

const PREVIEW = {
  format: "mapped",
  parser_version: "t",
  sha256: "ef".repeat(32),
  n_bytes: 4000,
  n_messages: 48,
  n_unparsed_lines: 2,
  excluded_reason_counts: {},
  speakers: [
    { speaker: "Alpha Synth", n_messages: 24, n_tokens: 240, register_check: VERDICT },
    { speaker: "Beta Synth", n_messages: 24, n_tokens: 240, register_check: VERDICT },
  ],
  register_check: VERDICT,
  warnings: [],
  mapping: MAPPING,
};

const PROPOSAL = {
  source: "assistant",
  assistant: "used",
  mapping: MAPPING,
  reasons: { speaker: "Short repeated values.", text: "Longest varied text.", timestamp: "ISO times." },
  rejected_because: [],
};

const CASE_ID = "0123456789abcdef0123456789abcdef";

type Seen = { method: string; path: string; body: string };

async function mockApi(
  page: Page,
  opts: { proposal?: unknown; extra?: (r: Seen, route: Route) => Promise<void> | undefined } = {},
): Promise<Seen[]> {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const r = { method: req.method(), path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (status: number, data: unknown) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    const answered = opts.extra?.(r, route);
    if (answered) return answered;
    if (r.path === "/v1/models") return ok(200, { models: [] });
    if (r.path === "/v1/cases") return ok(200, { cases: [] });
    if (r.path === "/v1/describe") return ok(503, { code: "agent_unavailable", message: "off" });
    if (r.path === "/v1/parse-preview") {
      if (!r.body.includes('name="mapping"'))
        return ok(422, { code: "needs_mapping", message: "file: this file's format isn't recognised." });
      return ok(200, PREVIEW);
    }
    if (r.path === "/v1/file-structure") return ok(200, STRUCTURE);
    if (r.path === "/v1/mapping-proposal") return ok(200, opts.proposal ?? PROPOSAL);
    if (r.path === "/v1/account-sample") return ok(200, { n_messages: 24, first: [], last: [] });
    return ok(404, { code: "not_found", message: "Not found." });
  });
  return seen;
}

async function addRecords(page: Page) {
  await page.goto("/mock/workspace");
  await page
    .locator('input[type="file"]')
    .setInputFiles({ name: "board-export.json", mimeType: "application/json", buffer: Buffer.from("[]") });
  await expect(page.getByRole("heading", { name: "board-export.json" })).toBeVisible();
}

const panel = (page: Page) => page.getByTestId("field-mapping");

test("mapping: a suggestion is only a proposal; preview, then use, makes a normal card", async ({ page }) => {
  const seen = await mockApi(page);
  await addRecords(page);
  await expect(page.getByRole("button", { name: /board-export\.json/ })).toContainText("Needs a field mapping");
  await expect(page.getByText("Needs a field mapping", { exact: true }).last()).toBeVisible();
  const p = panel(page);
  await expect(p.getByLabel("Message text")).toContainText("body (text, filled in 100%, median 10 words)");
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeDisabled();

  await p.getByRole("button", { name: "Suggest" }).click();
  const proposal = page.getByTestId("mapping-proposal");
  await expect(proposal.getByRole("heading")).toHaveText("Suggested by the local assistant: check it before using");
  await expect(proposal.getByRole("heading")).toBeFocused();
  await expect(proposal).toContainText("from.name (Short repeated values.)");
  // Never applied on its own: the choices are still empty.
  await expect(p.getByLabel("Account", { exact: true })).toHaveValue("");
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeDisabled();

  await proposal.getByRole("button", { name: "Copy to the choices" }).click();
  await expect(p.getByLabel("Account", { exact: true })).toHaveValue("from.name");
  await expect(p.getByLabel("Message text")).toHaveValue("body");
  await expect(p.getByLabel("Time (optional)")).toHaveValue("sent");
  await expect(p.getByText("Preview the counts before using the mapping.")).toBeVisible();
  await p.getByRole("button", { name: "Preview" }).click();
  const preview = page.getByTestId("mapping-preview");
  await expect(preview.getByRole("heading")).toHaveText("Preview: 48 messages from 2 accounts");
  await expect(preview).toContainText("Alpha Synth (24), Beta Synth (24)");
  await expect(preview).toContainText("2 records with no account or no text");
  const sent = seen.filter((x) => x.path === "/v1/parse-preview").at(-1)!.body;
  expect(sent).toContain(JSON.stringify(MAPPING));

  // The structure and proposal routes only receive the file.
  for (const path of ["/v1/file-structure", "/v1/mapping-proposal"])
    expect(seen.find((x) => x.path === path)!.body).not.toContain('name="mapping"');

  await p.getByRole("button", { name: "Use this mapping" }).click();
  await expect(page.getByText("E7 is read with the approved field mapping.")).toBeVisible();
  await expect(panel(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /board-export\.json/ })).toContainText("All 2 accounts usable");
  await expect(page.locator("dd", { hasText: "Account: from.name; Message text: body; Time: sent" })).toBeVisible();

  // Later requests for this file carry the approved mapping (account preview here).
  await page.getByRole("button", { name: "Show messages" }).click();
  await expect.poll(() => seen.find((x) => x.path === "/v1/account-sample")?.body ?? "").toContain('name="mapping"');
});

test("mapping: assistant off is labelled; a changed choice needs a new preview", async ({ page }) => {
  await mockApi(page, { proposal: { ...PROPOSAL, source: "heuristic", assistant: "off" } });
  await addRecords(page);
  const p = panel(page);
  await p.getByRole("button", { name: "Suggest" }).click();
  await expect(page.getByTestId("mapping-proposal").getByRole("heading")).toHaveText(
    "Suggested by fixed rules: the local assistant is off",
  );
  await p.getByLabel("Account", { exact: true }).selectOption("from.name");
  await p.getByLabel("Message text").selectOption("body");
  await p.getByRole("button", { name: "Preview" }).click();
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeEnabled();
  await p.getByLabel("Conversation (optional)").selectOption("id");
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeDisabled();
  await expect(page.getByTestId("mapping-preview")).toHaveCount(0);
  // The same field twice is refused before anything is sent.
  await p.getByLabel("Conversation (optional)").selectOption("body");
  await expect(p.getByText("Each field can be used for one thing only.")).toBeVisible();
  await expect(p.getByRole("button", { name: "Preview" })).toBeDisabled();

  // Sample rows show shapes, never values.
  await p.getByRole("button", { name: "Show 1 sample row (values hidden)" }).click();
  await expect(p.getByText("text, 54 characters, 10 words")).toBeVisible();
});

test("mapping: no suggestion when no field fits", async ({ page }) => {
  await mockApi(page, {
    proposal: { source: "heuristic", assistant: "rejected", mapping: null, reasons: {}, rejected_because: ["missing_role"] },
  });
  await addRecords(page);
  await panel(page).getByRole("button", { name: "Suggest" }).click();
  await expect(page.getByTestId("mapping-proposal")).toContainText("Choose the fields yourself.");
});

test("mapping: saving sends the mapping and its source; reopening re-applies it", async ({ page }) => {
  const file = {
    file_id: "E2",
    filename: "board-export.json",
    added_at: "2026-11-29T12:00:00Z",
    preview: PREVIEW,
    mapping_source: "assistant",
  };
  const saved = {
    case_id: CASE_ID,
    name: "Synthetic inquiry",
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:00:00Z",
    retention_days: 30,
    delete_after: "2026-12-29T12:00:00Z",
    n_files: 1,
    choices: { known: null, questioned: null },
    notes: "",
    links: [],
    files: [file],
  };
  const seen = await mockApi(page, {
    extra: (r, route) => {
      const ok = (data: unknown, status = 200) =>
        route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
      if (r.method === "GET" && r.path === "/v1/cases")
        return ok({ cases: [{ ...saved, files: undefined, choices: undefined, notes: undefined, links: undefined }] });
      if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return ok(saved);
      if (r.path === `/v1/cases/${CASE_ID}/files/E2/content`)
        return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "[]" });
      if (r.method === "POST" && r.path === `/v1/cases/${CASE_ID}/files`) return ok(file, 201);
      return undefined;
    },
  });
  await page.goto("/mock/workspace");
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Saved cases").selectOption({ label: "Synthetic inquiry (1 file)" });
  await bar.getByRole("button", { name: "Open" }).click();
  await expect(bar.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  await expect(page.locator("dd", { hasText: "Account: from.name; Message text: body; Time: sent" })).toBeVisible();
  await page.getByRole("button", { name: "Show messages" }).click();
  await expect.poll(() => seen.find((x) => x.path === "/v1/account-sample")?.body ?? "").toContain(JSON.stringify(MAPPING));

  // A new records file mapped in the open case is saved with its mapping and where it came from.
  await page
    .locator('input[type="file"]')
    .setInputFiles({ name: "second.json", mimeType: "application/json", buffer: Buffer.from("[]") });
  const p = panel(page);
  await p.getByRole("button", { name: "Suggest" }).click();
  await page.getByRole("button", { name: "Copy to the choices" }).click();
  await p.getByRole("button", { name: "Preview" }).click();
  await p.getByRole("button", { name: "Use this mapping" }).click();
  await expect.poll(() => seen.find((x) => x.method === "POST" && x.path.endsWith("/files"))?.body ?? "").toMatch(
    /name="mapping_source"\r?\n\r?\nassistant/,
  );
  const upload = seen.find((x) => x.method === "POST" && x.path.endsWith("/files"))!.body;
  expect(upload).toContain(JSON.stringify(MAPPING));
});
