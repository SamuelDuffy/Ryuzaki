import { expect, test, type Page, type Route } from "@playwright/test";

// Examiner tags on case files (F10). All names and files are synthetic; the API is mocked.
const PREVIEW = {
  format: "whatsapp",
  parser_version: "t",
  sha256: "ab".repeat(32),
  n_bytes: 900,
  n_messages: 30,
  n_unparsed_lines: 0,
  excluded_reason_counts: {},
  speakers: [
    { speaker: "Ana Vale", n_messages: 22, n_tokens: 300 },
    { speaker: "Ben Ruiz", n_messages: 8, n_tokens: 90 },
  ],
  warnings: [],
};
const CASE_ID = "0123456789abcdef0123456789abcdef";
const HINT = "Your own labels for sorting files. Tags never change what is compared, any score or any check.";

type Seen = { method: string; path: string; body: string };

function caseBody(over: Record<string, unknown> = {}) {
  return {
    case_id: CASE_ID,
    name: "Synthetic inquiry",
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:00:00Z",
    retention_days: 30,
    delete_after: "2026-12-29T12:00:00Z",
    n_files: 0,
    choices: { known: null, questioned: null },
    notes: "",
    links: [],
    files: [],
    ...over,
  };
}

async function mockApi(page: Page, handle: (r: Seen, ok: (d: unknown, s?: number) => Promise<void>, route: Route) => Promise<void> | undefined) {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const r = { method: req.method(), path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (data: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: data === undefined ? "" : JSON.stringify(data) });
    if (r.path === "/v1/models") return ok({ models: [] });
    if (r.path === "/v1/parse-preview") return ok(PREVIEW);
    const answered = handle(r, ok, route);
    if (answered) return answered;
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  return seen;
}

/** Add a tag to the file open in the detail panel. */
async function addTag(page: Page, fileId: string, tag: string) {
  const field = page.getByRole("combobox", { name: `New tag for ${fileId}` });
  await field.fill(tag);
  await field.press("Enter");
}

test("tags: add, show on cards, filter by tag, remove by keyboard (no service)", async ({ page }) => {
  await page.route("**/v1/**", (route) => route.abort());
  await page.goto("/workspace");
  const pool = page.getByRole("region", { name: "Files in this case" });
  const detail = page.locator("#file-detail");

  // E1 is open by default. Tags are labels only: the hint says so.
  await expect(detail.getByText(HINT)).toBeVisible();
  await expect(pool.getByRole("group", { name: "Show files by tag" })).toHaveCount(0);
  await addTag(page, "E1", "  disputed  ");
  await addTag(page, "E1", "seized   phone");
  await expect(detail.getByRole("button", { name: "Remove tag disputed from E1" })).toBeVisible();
  await expect(detail.getByRole("button", { name: "Remove tag seized phone from E1" })).toBeVisible();
  // Repeats (ignoring case) and empty tags are refused with a reason.
  await addTag(page, "E1", "DISPUTED");
  await expect(detail.getByRole("alert")).toHaveText("That tag is already on this file.");
  await addTag(page, "E1", "   ");
  await expect(detail.getByRole("alert")).toHaveText("Type a tag first.");
  await page.getByRole("combobox", { name: "New tag for E1" }).fill("");

  // Tag a second file.
  await pool.getByRole("button", { name: /osei-sent\.mbox/ }).click();
  await addTag(page, "E2", "work email");
  await addTag(page, "E2", "disputed");

  // Cards show their tags (read as part of the card's name).
  await expect(pool.getByRole("button", { name: /harbor-crew\.json.*Your tags: disputed, seized phone\./ })).toBeVisible();
  await expect(pool.getByRole("button", { name: /osei-sent\.mbox.*Your tags: work email, disputed\./ })).toBeVisible();

  // Filter by tag: only matching cards, the change is announced.
  const tagGroup = pool.getByRole("group", { name: "Show files by tag" });
  await expect(tagGroup.getByRole("button", { name: "Any tag" })).toHaveAttribute("aria-pressed", "true");
  await tagGroup.getByRole("button", { name: "Only files tagged work email (1)" }).click();
  await expect(tagGroup.getByRole("button", { name: "Only files tagged work email (1)" })).toHaveAttribute("aria-pressed", "true");
  await expect(pool.getByRole("status")).toHaveText("Showing 1 file tagged work email.");
  await expect(pool.getByRole("button", { name: /osei-sent\.mbox/ })).toBeVisible();
  await expect(pool.getByRole("button", { name: /harbor-crew\.json/ })).toHaveCount(0);

  // Keyboard: move to "disputed" and press Space.
  await tagGroup.getByRole("button", { name: "Only files tagged disputed (2)" }).focus();
  await page.keyboard.press("Space");
  await expect(pool.getByRole("status")).toHaveText("Showing 2 files tagged disputed.");
  await expect(pool.getByRole("button", { name: /harbor-crew\.json/ })).toBeVisible();
  await expect(pool.getByRole("button", { name: /tipline-chat\.txt/ })).toHaveCount(0);

  // Combined with the usable filter: E1 and E2 are both usable demo files.
  await pool.getByRole("button", { name: /^Needs attention/ }).click();
  await expect(pool.getByText("No files match these filters.")).toBeVisible();
  await pool.getByRole("button", { name: /^All \d/ }).click();

  await tagGroup.getByRole("button", { name: "Any tag" }).click();
  await expect(pool.getByRole("status")).toHaveText("Showing 6 files, any tag.");
  await expect(pool.getByRole("button", { name: /tipline-chat\.txt/ })).toBeVisible();

  // Remove a tag with the keyboard; focus moves to the next tag, then to the field.
  await pool.getByRole("button", { name: /harbor-crew\.json/ }).click();
  const first = detail.getByRole("button", { name: "Remove tag disputed from E1" });
  await first.focus();
  await page.keyboard.press("Enter");
  await expect(first).toHaveCount(0);
  await expect(pool.getByRole("status")).toHaveText("Tag “disputed” removed from E1.");
  const second = detail.getByRole("button", { name: "Remove tag seized phone from E1" });
  await expect(second).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("combobox", { name: "New tag for E1" })).toBeFocused();
  await expect(pool.getByRole("button", { name: /harbor-crew\.json.*Tags:/ })).toHaveCount(0);

  // Tags never touch the question or the checks.
  await expect(page.locator("#compare-button")).toBeDisabled();
});

test("tags: a saved case loads its tags and saves each change", async ({ page }) => {
  const file = { file_id: "E2", filename: "saved-chat.txt", added_at: "2026-11-29T12:00:00Z", preview: PREVIEW, tags: ["seized phone"] };
  let current = caseBody({ files: [file], n_files: 1 });
  const seen = await mockApi(page, (r, ok, route) => {
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [{ ...current, files: undefined, choices: undefined, notes: undefined }] });
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return ok(current);
    if (r.path === `/v1/cases/${CASE_ID}/files/E2/content`)
      return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic bytes" });
    if (r.method === "PUT" && r.path === `/v1/cases/${CASE_ID}/files/E2/tags`) {
      const tags = JSON.parse(r.body).tags as string[];
      const out = { ...file, tags };
      current = caseBody({ files: [out], n_files: 1 });
      return ok(out);
    }
    return undefined;
  });
  await page.goto("/workspace");
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Saved cases").selectOption({ label: "Synthetic inquiry (1 file)" });
  await bar.getByRole("button", { name: "Open" }).click();
  await expect(bar.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  const pool = page.getByRole("region", { name: "Files in this case" });
  await expect(pool.getByRole("button", { name: /saved-chat\.txt.*Your tags: seized phone\./ })).toBeVisible();
  // Opening writes nothing back.
  expect(seen.some((x) => x.method === "PUT")).toBe(false);

  await addTag(page, "E2", "disputed");
  await expect.poll(() => seen.filter((x) => x.method === "PUT").map((x) => JSON.parse(x.body))).toEqual([
    { tags: ["seized phone", "disputed"] },
  ]);
  await expect(bar.getByText("Saved on this computer")).toBeVisible();

  await page.getByRole("button", { name: "Remove tag seized phone from E2" }).click();
  await expect.poll(() => seen.filter((x) => x.method === "PUT").map((x) => JSON.parse(x.body)).at(-1)).toEqual({
    tags: ["disputed"],
  });
  await expect(pool.getByRole("button", { name: /saved-chat\.txt.*Your tags: disputed\./ })).toBeVisible();
  // Settles: no repeated writes once the service agrees.
  await page.waitForTimeout(300);
  expect(seen.filter((x) => x.method === "PUT")).toHaveLength(2);
});

test("tags: saving a new case stores the tags of uploaded files only", async ({ page }) => {
  let current = caseBody();
  const file = { file_id: "E7", filename: "tipline.txt", added_at: "2026-11-29T12:00:00Z", preview: PREVIEW, tags: [] as string[] };
  const seen = await mockApi(page, (r, ok) => {
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [] });
    if (r.method === "POST" && r.path === "/v1/cases") return ok(current, 201);
    if (r.method === "POST" && r.path === `/v1/cases/${CASE_ID}/files`) {
      current = caseBody({ files: [file], n_files: 1 });
      return ok(file, 201);
    }
    if (r.method === "PUT" && r.path === `/v1/cases/${CASE_ID}/files/E7/tags`) {
      const out = { ...file, tags: JSON.parse(r.body).tags as string[] };
      current = caseBody({ files: [out], n_files: 1 });
      return ok(out);
    }
    if (r.method === "PATCH" && r.path === `/v1/cases/${CASE_ID}`) return ok(current);
    return undefined;
  });
  await page.goto("/workspace");
  // A demo file's tag stays in this tab only.
  await addTag(page, "E1", "demo only");
  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  await addTag(page, "E7", "seized phone");

  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Case name").fill("Synthetic inquiry");
  await bar.getByRole("button", { name: "Save case" }).click();
  await expect(bar.getByText("Saved on this computer")).toBeVisible();
  const puts = seen.filter((x) => x.method === "PUT");
  expect(puts.map((x) => [x.path, JSON.parse(x.body)])).toEqual([
    [`/v1/cases/${CASE_ID}/files/E7/tags`, { tags: ["seized phone"] }],
  ]);
  // The tags went in before the choices, and nothing about tags reached a comparison.
  expect(seen.some((x) => x.path.includes("comparison"))).toBe(false);
});
