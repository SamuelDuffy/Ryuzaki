import { expect, test, type Page } from "@playwright/test";

// F6 account preview and alias links, A6 suggestions, against mocked /v1 routes.
// All names, messages and files are synthetic.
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
const SAMPLE = {
  n_messages: 22,
  first: [
    { position: 1, timestamp_utc: "2026-01-01T10:00:00Z", text: "synthetic opening line", truncated: false },
    { position: 2, timestamp_utc: null, text: "synthetic second line", truncated: true },
  ],
  last: [{ position: 22, timestamp_utc: "2026-01-03T09:30:00Z", text: "synthetic closing line", truncated: false }],
};
const CASE_ID = "0123456789abcdef0123456789abcdef";

type Seen = { method: string; path: string; body: string };

async function mockApi(page: Page, cases: (r: Seen) => unknown = () => undefined) {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const r = { method: req.method(), path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (data: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    if (r.path === "/v1/models") return ok({ models: [] });
    if (r.path === "/v1/parse-preview") return ok(PREVIEW);
    if (r.path === "/v1/account-sample") return ok(SAMPLE);
    const answer = cases(r);
    if (answer !== undefined) return ok(answer, r.method === "POST" ? 201 : 200);
    if (r.method === "GET" && r.path === "/v1/cases") return ok({ cases: [] });
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  return seen;
}

test("suggestions are never applied by themselves; Link, Unlink and Dismiss work by keyboard", async ({ page }) => {
  await page.route("**/v1/**", (route) => route.abort()); // no service needed for names
  await page.goto("/workspace");
  const panel = page.getByRole("region", { name: "Linked accounts" });
  // A fixed accessible name; the visible Show/Hide text and aria-expanded carry the state, and
  // aria-controls points at the details only while they exist.
  const toggle = panel.getByRole("button", { name: "Linked accounts details" });
  await expect(toggle).toHaveText("Show");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(toggle).not.toHaveAttribute("aria-controls");
  await toggle.click();
  await expect(toggle).toHaveText("Hide");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(toggle).toHaveAttribute("aria-controls", "alias-body");
  await expect(panel.getByRole("heading", { name: "Suggestions from account names" })).toBeVisible();
  await expect(panel.getByText("Same name apart from a trailing _ or digits")).toBeVisible();
  await expect(panel.getByText("Email address matches the initial and surname")).toBeVisible();
  await expect(panel.getByRole("heading", { name: "Treated as one person (your assumption)" })).toHaveCount(0);

  const link = panel.getByRole("button", { name: "Link mothlight in E1 and mothlight_ in E4 as one person" });
  await link.focus();
  await page.keyboard.press("Enter");
  // Link asks for the basis first: similar names is pre-selected, but nothing is linked until
  // the examiner confirms it.
  const basis = panel.getByRole("group", { name: "Basis for linking mothlight in E1 and mothlight_ in E4" });
  await expect(basis.getByLabel("Based on")).toBeFocused();
  await expect(basis.getByLabel("Based on")).toHaveValue("account_names");
  await expect(panel.getByRole("heading", { name: "Treated as one person (your assumption)" })).toHaveCount(0);
  // Cancel puts focus back on Link and links nothing.
  await panel.getByRole("button", { name: "Cancel linking mothlight in E1 and mothlight_ in E4" }).click();
  await expect(link).toBeFocused();
  await expect(basis).toHaveCount(0);
  await page.keyboard.press("Enter");
  const confirm = panel.getByRole("button", { name: "Confirm link mothlight in E1 and mothlight_ in E4 as one person" });
  // Other needs a note before it can be confirmed.
  await basis.getByLabel("Based on").selectOption("other");
  await expect(confirm).toBeDisabled();
  await expect(basis.getByText("Add a short note for Other.")).toBeVisible();
  await basis.getByLabel("Based on").selectOption("account_names");
  await confirm.focus();
  await page.keyboard.press("Enter");
  const linkedHeading = panel.getByRole("heading", { name: "Treated as one person (your assumption)" });
  await expect(linkedHeading).toBeFocused();
  await expect(panel.getByText("Linked by you from a name suggestion")).toBeVisible();
  await expect(panel.getByText("Basis: similar account names")).toBeVisible();
  // Focus on the linked list says it; the status line stays quiet so it isn't heard twice.
  await expect(panel.getByRole("status")).toHaveText("");
  await expect(link).toHaveCount(0);

  await panel.getByRole("button", { name: "Dismiss the suggestion k_osei in E1 and kofi.osei@example.org in E2" }).click();
  await expect(panel.getByRole("heading", { name: "Suggestions from account names" })).toHaveCount(0);

  // A chosen side that is linked: only that account's messages are compared.
  await page.getByRole("button", { name: "Use mothlight as known writing" }).click();
  await expect(panel.getByText("Known writing uses only mothlight’s messages unless you tick “Include linked accounts” in the question.")).toBeVisible();

  await panel.getByRole("button", { name: "Unlink mothlight in E1 and mothlight_ in E4" }).click();
  await expect(panel.getByRole("heading", { name: "Linked accounts" })).toBeFocused();
  await expect(panel.getByRole("button", { name: "Link mothlight in E1 and mothlight_ in E4 as one person" })).toBeVisible();
  await expect(panel.getByRole("status")).toHaveText("Unlinked mothlight in E1 and mothlight_ in E4.");
  // Folding the details clears the status line.
  await toggle.click();
  await expect(panel.getByRole("status")).toHaveText("");
});

test("link two accounts by hand, and see a warning when both sides are linked", async ({ page }) => {
  await page.route("**/v1/**", (route) => route.abort());
  await page.goto("/workspace");
  const panel = page.getByRole("region", { name: "Linked accounts" });
  await panel.getByRole("button", { name: "Linked accounts details" }).click();
  const button = panel.getByRole("button", { name: "Link as one person" });
  await expect(button).toBeDisabled();
  await panel.getByLabel("First account").selectOption({ label: "Dee (in E3, tipline-chat.txt)" });
  await panel.getByLabel("Second account").selectOption({ label: "Dee (in E3, tipline-chat.txt)" });
  await expect(panel.getByText("Choose two different accounts.")).toBeVisible();
  await expect(button).toBeDisabled();
  await panel.getByLabel("Second account").selectOption({ label: "wrenfield (in E1, harbor-crew.json)" });
  // A basis is required: nothing is pre-selected for a link made by hand.
  await expect(panel.getByText("Choose what the link is based on.")).toBeVisible();
  await expect(button).toBeDisabled();
  const based = panel.getByLabel("Based on");
  await expect(based).toHaveAttribute("aria-required", "true");
  await based.selectOption({ label: "Other" });
  await expect(panel.getByText("Add a short note for Other.")).toBeVisible();
  await expect(button).toBeDisabled();
  await panel.getByLabel("Note").fill("  synthetic shared device note  ");
  await expect(button).toBeEnabled();
  await based.selectOption({ label: "Case documents (e.g. subscriber records)" });
  await panel.getByLabel("Note").fill("");
  await button.click();
  await expect(panel.getByText("Linked by you", { exact: true })).toBeVisible();
  await expect(panel.getByText("Basis: case documents", { exact: true })).toBeVisible();
  await expect(panel.getByLabel("First account")).toHaveValue("");
  await expect(panel.getByLabel("Based on")).toHaveValue("");

  await page.getByRole("button", { name: /^E3/ }).click();
  await page.getByRole("button", { name: "Use Dee as questioned writing" }).click();
  await page.getByRole("button", { name: /^E1/ }).click();
  await page.getByRole("button", { name: "Use wrenfield as known writing" }).click();
  await expect(panel.getByText("You linked the questioned and known accounts as one person.", { exact: false })).toBeVisible();
});

test("account preview: shown only on request, with a caution, and hidden again", async ({ page }) => {
  const seen = await mockApi(page);
  await page.goto("/workspace");
  // Demo files have no messages. The check is folded until opened.
  await page.locator("#file-detail summary", { hasText: "Check an account" }).click();
  await expect(page.getByText("Demo files have no messages to show.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Show messages" })).toBeDisabled();

  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  const detail = page.locator("#file-detail");
  await detail.locator("summary", { hasText: "Check an account" }).click();
  await expect(detail.getByText("Reading messages can sway your view of the writing.", { exact: false })).toBeVisible();
  await expect(detail.getByText("Not recorded: this file isn’t in a saved case.")).toBeVisible();
  await expect(detail.getByText("synthetic opening line")).toHaveCount(0);
  expect(seen.some((x) => x.path === "/v1/account-sample")).toBe(false);

  await detail.getByLabel("Account", { exact: true }).selectOption("Ben Ruiz");
  const show = detail.getByRole("button", { name: "Show messages" });
  await expect(show).toHaveAttribute("aria-expanded", "false");
  await show.click();
  await expect(detail.getByText("synthetic opening line")).toBeVisible();
  await expect(detail.getByText("synthetic closing line")).toBeVisible();
  await expect(detail.getByText("(cut short)")).toBeVisible();
  await expect(detail.getByText("19 messages not shown")).toBeVisible();
  await expect(detail.getByText("The first 2 and last 1 of 22 messages from Ben Ruiz", { exact: false })).toBeVisible();
  await expect(detail.getByText("Message 1, 1 Jan 2026, 10:00 UTC")).toBeVisible();
  const req = seen.find((x) => x.path === "/v1/account-sample")!;
  expect(req.body).toMatch(/name="speaker"\r?\n\r?\nBen Ruiz/);
  expect(req.body).toMatch(/name="n"\r?\n\r?\n5/);
  // Not in a saved case: nothing to record against.
  expect(req.body).not.toMatch(/name="case_id"/);

  const hide = detail.getByRole("button", { name: "Hide messages" });
  await expect(hide).toHaveAttribute("aria-expanded", "true");
  await expect(hide).toBeFocused();
  await hide.press("Enter");
  await expect(detail.getByText("synthetic opening line")).toHaveCount(0);
  await expect(detail.getByRole("button", { name: "Show messages" })).toBeFocused();
});

test("links are saved with the case and restored when it is opened", async ({ page }) => {
  const file = (id: string, name: string, speakers: string[]) => ({
    file_id: id,
    filename: name,
    added_at: "2026-11-29T12:00:00Z",
    preview: { ...PREVIEW, speakers: speakers.map((s) => ({ speaker: s, n_messages: 22, n_tokens: 300 })) },
  });
  const files = [file("E1", "chat-a.txt", ["bob", "Ana Vale"]), file("E2", "chat-b.txt", ["bob_"])];
  const base = {
    case_id: CASE_ID,
    name: "Synthetic inquiry",
    created_at: "2026-11-29T12:00:00Z",
    updated_at: "2026-11-29T12:00:00Z",
    retention_days: 30,
    delete_after: "2026-12-29T12:00:00Z",
    n_files: 2,
    choices: { known: null, questioned: null },
    notes: "",
    files,
    links: [{ a: { file_id: "E1", account: "bob" }, b: { file_id: "E2", account: "bob_" }, source: "suggestion" }],
  };
  let current = base;
  const seen = await mockApi(page, (r) => {
    if (r.method === "GET" && r.path === "/v1/cases") return { cases: [{ ...base, files: undefined }] };
    if (r.method === "GET" && r.path === `/v1/cases/${CASE_ID}`) return current;
    if (r.path.endsWith("/content")) return "synthetic bytes";
    if (r.method === "PATCH" && r.path === `/v1/cases/${CASE_ID}`) {
      current = { ...current, ...JSON.parse(r.body) };
      return current;
    }
    return undefined;
  });
  await page.goto("/workspace");
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Saved cases").selectOption({ label: "Synthetic inquiry (2 files)" });
  await bar.getByRole("button", { name: "Open" }).click();
  await expect(bar.getByText("Opened “Synthetic inquiry”.")).toBeVisible();
  const panel = page.getByRole("region", { name: "Linked accounts" });
  await panel.getByRole("button", { name: "Linked accounts details" }).click();
  await expect(panel.getByRole("button", { name: "Unlink bob in E1 and bob_ in E2" })).toBeVisible();
  // A link saved before the basis was asked for says so; opening doesn't re-save it.
  await expect(panel.getByText("Basis not recorded")).toBeVisible();
  expect(seen.some((x) => x.method === "PATCH")).toBe(false);

  // A stored file of a saved case: showing messages is recorded against it.
  const detail = page.locator("#file-detail");
  await expect(detail.getByText("Not recorded", { exact: false })).toHaveCount(0);
  await page.locator("#file-detail summary", { hasText: "Check an account" }).click();
  await detail.getByRole("button", { name: "Show messages" }).click();
  await expect(detail.getByText("synthetic opening line")).toBeVisible();
  const sample = seen.find((x) => x.path === "/v1/account-sample")!;
  expect(sample.body).toMatch(new RegExp(`name="case_id"\\r?\\n\\r?\\n${CASE_ID}`));
  expect(sample.body).toMatch(/name="file_id"\r?\n\r?\nE[12]\r?\n/);

  // A new link is saved; an unlinked one is removed from the case.
  await panel.getByLabel("First account").selectOption({ label: "Ana Vale (in E1, chat-a.txt)" });
  await panel.getByLabel("Second account").selectOption({ label: "bob_ (in E2, chat-b.txt)" });
  await panel.getByLabel("Based on").selectOption("other");
  await panel.getByLabel("Note").fill("  per subscriber record  ");
  await panel.getByRole("button", { name: "Link as one person" }).click();
  await expect(panel.getByText("Basis: other (per subscriber record)")).toBeVisible();
  await expect
    .poll(() => seen.filter((x) => x.method === "PATCH").map((x) => JSON.parse(x.body).links?.length))
    .toContain(2);
  const patch = seen.filter((x) => x.method === "PATCH").at(-1)!;
  expect(JSON.parse(patch.body)).toEqual({
    links: [
      { a: { file_id: "E1", account: "bob" }, b: { file_id: "E2", account: "bob_" }, source: "suggestion", basis: null, basis_note: null },
      {
        a: { file_id: "E1", account: "Ana Vale" },
        b: { file_id: "E2", account: "bob_" },
        source: "examiner",
        basis: "other",
        basis_note: "per subscriber record",
      },
    ],
  });
  await panel.getByRole("button", { name: "Unlink bob in E1 and bob_ in E2" }).click();
  await expect
    .poll(() => seen.filter((x) => x.method === "PATCH").map((x) => JSON.parse(x.body).links?.length))
    .toContain(1);
  // No message text ever goes into a case request.
  expect(seen.filter((x) => x.path.startsWith("/v1/cases")).every((x) => !x.body.includes("synthetic"))).toBe(true);
});

test("saving a case keeps links between its files, not links to demo files", async ({ page }) => {
  const created = {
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
    links: [],
  };
  const seen = await mockApi(page, (r) => {
    if (r.method === "POST" && r.path === "/v1/cases") return created;
    if (r.method === "POST" && r.path.endsWith("/files"))
      return { file_id: "E7", filename: "x.txt", added_at: "2026-11-29T12:00:00Z", preview: PREVIEW };
    if (r.method === "PATCH") return { ...created, ...JSON.parse(r.body) };
    return undefined;
  });
  await page.goto("/workspace");
  const input = page.locator('input[type="file"]');
  await input.setInputFiles({ name: "chat-a.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  await input.setInputFiles({ name: "chat-b.txt", mimeType: "text/plain", buffer: Buffer.from("y") });
  await expect(page.getByText("Added E8.")).toBeVisible();
  const panel = page.getByRole("region", { name: "Linked accounts" });
  await panel.getByRole("button", { name: "Linked accounts details" }).click();
  await panel.getByRole("button", { name: "Link Ana Vale in E7 and Ana Vale in E8 as one person" }).click();
  await panel.getByRole("button", { name: "Confirm link Ana Vale in E7 and Ana Vale in E8 as one person" }).click();
  await panel.getByRole("button", { name: "Link mothlight in E1 and mothlight_ in E4 as one person" }).click();
  await panel.getByRole("group", { name: "Basis for linking mothlight in E1 and mothlight_ in E4" }).getByLabel("Based on").selectOption("examiner_knowledge");
  await panel.getByRole("button", { name: "Confirm link mothlight in E1 and mothlight_ in E4 as one person" }).click();
  await expect(panel.getByText("Basis: examiner’s own knowledge")).toBeVisible();
  const bar = page.getByRole("region", { name: "Saved case" });
  await bar.getByLabel("Case name").fill("Synthetic inquiry");
  await bar.getByRole("button", { name: "Save case" }).click();
  await expect(bar.getByText("Saved on this computer")).toBeVisible();
  const patch = seen.find((x) => x.method === "PATCH")!;
  expect(JSON.parse(patch.body).links).toEqual([
    {
      a: { file_id: "E7", account: "Ana Vale" },
      b: { file_id: "E8", account: "Ana Vale" },
      source: "suggestion",
      basis: "account_names",
      basis_note: null,
    },
  ]);
});

test("suggestions involving the questioned account are held back until asked for", async ({ page }) => {
  await page.goto("/workspace");
  await page.getByRole("button", { name: /harbor-crew\.json/ }).click();
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  const panel = page.getByRole("region", { name: "Linked accounts" });
  await expect(panel.getByText("1 held back", { exact: false })).toBeVisible();
  await panel.getByRole("button", { name: "Linked accounts details" }).click();
  const link = panel.getByRole("button", { name: "Link k_osei in E1 and kofi.osei@example.org in E2 as one person" });
  await expect(link).toHaveCount(0);
  // Suggestions not involving the questioned account are still shown.
  await expect(panel.getByRole("button", { name: "Link mothlight in E1 and mothlight_ in E4 as one person" })).toBeVisible();
  await expect(panel.getByText(/involves the questioned account/)).toBeVisible();
  await panel.getByRole("button", { name: "Show anyway" }).click();
  await expect(link).toBeVisible();
  // Choosing a different questioned account holds its suggestions back again.
  await page.getByRole("button", { name: "Use mothlight as questioned writing" }).click();
  await expect(panel.getByRole("button", { name: "Link mothlight in E1 and mothlight_ in E4 as one person" })).toHaveCount(0);
  await expect(link).toBeVisible();
});
