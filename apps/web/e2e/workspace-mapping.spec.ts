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

const AUTHOR = "Author (who wrote each message)";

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
  await page.goto("/workspace");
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
  await expect(p).toContainText("No message text is read or shown until you preview.");
  // Options are bare field paths; the chosen field's statistics are in a hint under the select.
  await expect(p.getByLabel("Message text").locator("option", { hasText: "body" })).toHaveText("body");
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeDisabled();

  await p.getByRole("button", { name: "Suggest" }).click();
  const proposal = page.getByTestId("mapping-proposal");
  await expect(proposal.getByRole("heading")).toHaveText("Suggested by the local assistant: check it before using");
  await expect(proposal.getByRole("heading")).toBeFocused();
  await expect(proposal).toContainText("from.name (Short repeated values.)");
  // Never applied on its own: the choices are still empty.
  await expect(p.getByLabel(AUTHOR, { exact: true })).toHaveValue("");
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeDisabled();

  await proposal.getByRole("button", { name: "Copy to the choices" }).click();
  await expect(p.getByLabel(AUTHOR, { exact: true })).toHaveValue("from.name");
  await expect(p.getByLabel("Message text")).toHaveValue("body");
  await expect(p.getByLabel("Time (optional)")).toHaveValue("sent");
  await expect(p.getByLabel("Message text")).toHaveAccessibleDescription("body: text, filled in 100%, median 10 words.");
  await expect(p.getByText("Preview the counts before using the mapping.")).toBeVisible();
  await p.getByRole("button", { name: "Preview" }).click();
  const preview = page.getByTestId("mapping-preview");
  await expect(preview.getByRole("heading")).toHaveText("Preview: 48 messages from 2 accounts");
  await expect(preview).toContainText("Alpha Synth (24), Beta Synth (24)");
  await expect(preview).toContainText("2 records with no author or no text");
  const sent = seen.filter((x) => x.path === "/v1/parse-preview").at(-1)!.body;
  expect(sent).toContain(JSON.stringify(MAPPING));

  // The structure and proposal routes only receive the file.
  for (const path of ["/v1/file-structure", "/v1/mapping-proposal"])
    expect(seen.find((x) => x.path === path)!.body).not.toContain('name="mapping"');

  await p.getByRole("button", { name: "Use this mapping" }).click();
  await expect(page.getByText("E7 is read with the approved field mapping.")).toBeVisible();
  await expect(panel(page)).toHaveCount(0);
  await expect(page.getByRole("button", { name: /board-export\.json/ })).toContainText("All 2 accounts usable");
  // The Cleaning row uses the mapping preview's wording.
  await expect(page.locator("dd", { hasText: "Left out: 2 records with no author or no text." })).toBeVisible();
  await expect(page.locator("dd", { hasText: `${AUTHOR}: from.name; Message text: body; Time: sent` })).toBeVisible();

  // Later requests for this file carry the approved mapping (account preview here).
  await page.locator("#file-detail summary", { hasText: "Check an account" }).click();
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
  await p.getByLabel(AUTHOR, { exact: true }).selectOption("from.name");
  await p.getByLabel("Message text").selectOption("body");
  await p.getByRole("button", { name: "Preview" }).click();
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeEnabled();
  await p.getByLabel("Conversation (optional)").selectOption("id");
  await expect(p.getByRole("button", { name: "Use this mapping" })).toBeDisabled();
  await expect(page.getByTestId("mapping-preview")).toHaveCount(0);
  // The same field twice is refused before anything is sent.
  await p.getByLabel("Conversation (optional)").selectOption("body");
  const clash = p.getByRole("alert");
  await expect(clash).toHaveText(
    "Message text and Conversation both use the same field. Each field can be used for one thing only.",
  );
  const clashId = await clash.getAttribute("id");
  expect(clashId).toBeTruthy();
  for (const label of ["Message text", "Conversation (optional)"]) {
    await expect(p.getByLabel(label)).toHaveAttribute("aria-invalid", "true");
    expect(await p.getByLabel(label).getAttribute("aria-describedby")).toContain(clashId!);
  }
  await expect(p.getByLabel(AUTHOR, { exact: true })).not.toHaveAttribute("aria-invalid", "true");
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
  await page.goto("/workspace");
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Saved cases").selectOption({ label: "Synthetic inquiry (1 file)" });
  await bar.getByRole("button", { name: "Open" }).click();
  await expect(bar.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  await expect(page.locator("dd", { hasText: `${AUTHOR}: from.name; Message text: body; Time: sent` })).toBeVisible();
  await page.locator("#file-detail summary", { hasText: "Check an account" }).click();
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
  // The suggestion that was shown is recorded with it (field paths and codes only).
  expect(upload).toContain('name="mapping_proposal"');
  expect(upload).toContain(JSON.stringify({ source: "assistant", mapping: MAPPING, rejected_because: [] }));
});

test("mapping: other fields that could be the author or the text are named", async ({ page }) => {
  await mockApi(page, {
    proposal: {
      ...PROPOSAL,
      source: "heuristic",
      assistant: "rejected",
      rejected_because: ["speaker_named_like_someone_else"],
      alternatives: { speaker: ["to.name", "reply_to.author"], text: ["quoted"] },
    },
  });
  await addRecords(page);
  await panel(page).getByRole("button", { name: "Suggest" }).click();
  const proposal = page.getByTestId("mapping-proposal");
  await expect(proposal.getByRole("heading")).toHaveText(
    "Suggested by fixed rules: the assistant’s suggestion didn’t pass the checks",
  );
  await expect(proposal).toContainText(`${AUTHOR}from.name (Short repeated values.)`);
  await expect(page.getByTestId("mapping-alternatives-speaker")).toHaveText(
    "Other fields could also be the author: to.name, reply_to.author — check which is right.",
  );
  await expect(page.getByTestId("mapping-alternatives-text")).toHaveText(
    "Other fields could also be the text: quoted — check which is right.",
  );
});

test("mapping: hints, required fields, and busy buttons keep focus", async ({ page }) => {
  let release: () => void = () => {};
  const gate = new Promise<void>((r) => (release = r));
  await mockApi(page, {
    extra: (r, route) =>
      r.path === "/v1/mapping-proposal"
        ? (async () => {
            await gate;
            await route.fulfill({
              status: 500,
              contentType: "application/json",
              body: JSON.stringify({ code: "internal_error", message: "Failed." }),
            });
          })()
        : undefined,
  });
  await addRecords(page);
  const p = panel(page);
  await expect(p.getByLabel(AUTHOR, { exact: true })).toHaveAttribute("aria-required", "true");
  await expect(p.getByLabel("Message text")).toHaveAttribute("aria-required", "true");
  await expect(p.getByLabel("Time (optional)")).not.toHaveAttribute("aria-required", "true");
  await expect(p.getByLabel("Time (optional)")).toHaveAccessibleDescription(
    "Without a time, the date-gap and AI-era checks can’t run.",
  );
  await p.getByLabel(AUTHOR, { exact: true }).selectOption("from.name");
  await expect(p.getByLabel(AUTHOR, { exact: true })).toHaveAccessibleDescription(
    "from.name: text, filled in 100%, median 2 words, 4% distinct.",
  );

  const suggest = p.getByRole("button", { name: "Suggest" });
  await suggest.focus();
  await page.keyboard.press("Enter");
  await expect(suggest).toHaveText("Suggesting…");
  await expect(suggest).toHaveAttribute("aria-disabled", "true");
  // Not the `disabled` attribute (that would drop the keyboard focus).
  expect(await suggest.evaluate((b) => (b as HTMLButtonElement).disabled)).toBe(false);
  await expect(suggest).toBeFocused();
  await expect(p.getByTestId("mapping-busy")).toHaveText("Suggesting…");
  release();
  await expect(p.getByRole("alert")).toBeVisible();
  await expect(suggest).toHaveText("Suggest");
  await expect(suggest).toBeFocused();
  await expect(p.getByTestId("mapping-busy")).toHaveText("");
});
