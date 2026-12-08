import { expect, test, type Page, type Route } from "@playwright/test";

// Saved cases (F3) against mocked /v1 routes. All names and files are synthetic.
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
    // The handler returns the fulfil promise for routes it answers, undefined otherwise.
    const answered = handle(r, ok, route);
    if (answered) return answered;
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  return seen;
}

test("cases: save the workspace, choices follow, then delete the case", async ({ page }) => {
  let current = caseBody();
  const seen = await mockApi(page, (r, ok) => {
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [] });
    if (r.method === "POST" && r.path === "/v1/cases") return ok(current, 201);
    if (r.method === "POST" && r.path === `/v1/cases/${CASE_ID}/files`) {
      const file = { file_id: "E7", filename: "tipline.txt", added_at: "2026-11-29T12:00:00Z", preview: PREVIEW };
      current = caseBody({ files: [file], n_files: 1 });
      return ok(file, 201);
    }
    if (r.method === "PATCH" && r.path === `/v1/cases/${CASE_ID}`) {
      current = { ...current, choices: { known: null, questioned: null, ...JSON.parse(r.body) } };
      return ok(current);
    }
    if (r.method === "DELETE" && r.path === `/v1/cases/${CASE_ID}`) return ok(undefined, 204);
    return undefined;
  });
  await page.goto("/workspace");
  const bar = page.getByRole("region", { name: "Saved case" });
  await expect(bar.getByText("Not saved. Added files are read but not kept.")).toBeVisible();

  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  await page.getByRole("button", { name: "Use Ana Vale as known writing" }).click();

  // A name is required; the field gets focus.
  await bar.getByRole("button", { name: "Save case" }).click();
  await expect(bar.getByText("Give the case a name first.")).toBeVisible();
  await expect(bar.getByLabel("Case name")).toBeFocused();
  await bar.getByLabel("Case name").fill("Synthetic inquiry");
  await bar.getByLabel("Keep for").selectOption("30");
  await bar.getByRole("button", { name: "Save case" }).click();

  await expect(bar.getByText("Saved on this computer")).toBeVisible();
  await expect(bar.getByText("Synthetic inquiry", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Synthetic inquiry" })).toBeVisible();
  await expect(page.getByText("Synthetic demo case")).toHaveCount(0);
  await expect(bar).toContainText("Kept until 29 Dec 2026, then deleted from this computer");
  const create = seen.find((x) => x.method === "POST" && x.path === "/v1/cases");
  expect(JSON.parse(create!.body)).toEqual({ name: "Synthetic inquiry", retention_days: 30 });
  const upload = seen.find((x) => x.path.endsWith("/files"));
  expect(upload?.body).toMatch(/name="file_id"\r?\n\r?\nE7/);
  // Only the uploaded side is saved; nothing about the demo files.
  const patch = seen.find((x) => x.method === "PATCH");
  expect(JSON.parse(patch!.body)).toEqual({ known: { file_id: "E7", account: "Ana Vale" }, questioned: null });

  // Changing a choice saves it.
  await page.getByRole("button", { name: "Use Ben Ruiz as questioned writing" }).click();
  await expect
    .poll(() => seen.filter((x) => x.method === "PATCH").map((x) => JSON.parse(x.body).questioned?.account ?? null))
    .toContain("Ben Ruiz");

  // Delete asks first; Keep returns focus to Delete case.
  await bar.getByRole("button", { name: "Delete case" }).click();
  await expect(bar.getByRole("button", { name: "Keep" })).toBeFocused();
  await bar.getByRole("button", { name: "Keep" }).click();
  await expect(bar.getByRole("button", { name: "Delete case" })).toBeFocused();
  await bar.getByRole("button", { name: "Delete case" }).click();
  await bar.getByRole("button", { name: "Delete for good" }).click();
  await expect(bar.getByText("Deleted “Synthetic inquiry” and its files from this computer.")).toBeVisible();
  expect(seen.some((x) => x.method === "DELETE" && x.path === `/v1/cases/${CASE_ID}`)).toBe(true);
  await expect(page.getByRole("button", { name: /tipline\.txt/ })).toHaveCount(0);
  await expect(bar.getByRole("button", { name: "Save case" })).toBeVisible();
});

test("cases: open a saved case restores its files and choices", async ({ page }) => {
  const file = { file_id: "E2", filename: "saved-chat.txt", added_at: "2026-11-29T12:00:00Z", preview: PREVIEW };
  const saved = caseBody({ files: [file], n_files: 1, choices: { known: { file_id: "E2", account: "Ana Vale" }, questioned: null } });
  const seen = await mockApi(page, (r, ok, route) => {
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [{ ...saved, files: undefined, choices: undefined, notes: undefined }] });
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return ok(saved);
    if (r.path === `/v1/cases/${CASE_ID}/files/E2/content`)
      return route.fulfill({ status: 200, contentType: "application/octet-stream", body: "synthetic bytes" });
    return undefined;
  });
  await page.goto("/workspace");
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Saved cases").selectOption({ label: "Synthetic inquiry (1 file)" });
  await bar.getByRole("button", { name: "Open" }).click();
  await expect(bar.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  await expect(page.getByRole("button", { name: /saved-chat\.txt/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /harbor-crew\.json/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Use Ana Vale as known writing" })).toHaveAttribute("aria-pressed", "true");
  expect(seen.some((x) => x.path.endsWith("/files/E2/content"))).toBe(true);
  // Opening does not write anything back.
  expect(seen.some((x) => x.method === "PATCH")).toBe(false);
});

test("cases: without the service the bar says saving needs it", async ({ page }) => {
  await page.route("**/v1/**", (route) => route.abort());
  await page.goto("/workspace");
  await expect(page.getByText("Saving a case needs the Ryuzaki service running on this computer.")).toBeVisible();
});

test("cases: a saved case with no files opens without a file panel, and nothing breaks", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const saved = caseBody({ name: "Empty inquiry" });
  await mockApi(page, (r, ok) => {
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [{ ...saved, files: undefined, choices: undefined, notes: undefined }] });
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return ok(saved);
    return undefined;
  });
  await page.goto("/workspace");
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Saved cases").selectOption({ label: "Empty inquiry (0 files)" });
  await bar.getByRole("button", { name: "Open" }).click();
  await expect(bar.getByText("Opened “Empty inquiry”.")).toBeVisible();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Empty inquiry");
  await expect(page.getByText("No files match these filters.")).toBeVisible();
  await expect(page.locator("#file-detail")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Add files" })).toBeEnabled();
  expect(errors).toEqual([]);
});
