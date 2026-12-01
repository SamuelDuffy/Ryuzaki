import { expect, test, type Page } from "@playwright/test";

// A3 file descriptions (mocked /v1/describe) and A5 alternatives when a check blocks the pair.
// All names and files are synthetic.

const PREVIEW = {
  format: "whatsapp",
  parser_version: "t",
  sha256: "cd".repeat(32),
  n_bytes: 900,
  n_messages: 30,
  n_unparsed_lines: 0,
  excluded_reason_counts: {},
  speakers: [
    { speaker: "Ana Vale", n_messages: 22, n_tokens: 300, first_message_utc: "2024-04-11T09:00:00Z", last_message_utc: "2024-04-30T18:00:00Z" },
    { speaker: "Ben Ruiz", n_messages: 8, n_tokens: 90, first_message_utc: "2024-04-12T09:00:00Z", last_message_utc: "2024-04-29T18:00:00Z" },
  ],
  warnings: [],
};

type Seen = { path: string; body: string };

async function mockApi(page: Page, describe: { status: number; body: unknown }): Promise<Seen[]> {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    seen.push({ path, body: req.postData() ?? "" });
    const ok = (status: number, data: unknown) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(data) });
    if (path === "/v1/models") return ok(200, { models: [] });
    if (path === "/v1/cases") return ok(200, { cases: [] });
    if (path === "/v1/parse-preview") return ok(200, PREVIEW);
    if (path === "/v1/describe") return ok(describe.status, describe.body);
    return ok(404, { code: "not_found", message: "Not found." });
  });
  return seen;
}

async function addFile(page: Page) {
  await page.goto("/mock/workspace");
  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByRole("heading", { name: "tipline.txt" })).toBeVisible();
}

test("describe: the assistant's sentence sits with the facts, labelled; only counts are sent", async ({ page }) => {
  const sentence = "A WhatsApp export of text messages: 2 accounts and 30 messages, 11 to 30 April 2024.";
  const seen = await mockApi(page, { status: 200, body: { sentence, source: "assistant", rejected_because: [] } });
  await addFile(page);
  const summary = page.getByTestId("file-summary");
  await expect(summary).toContainText(sentence);
  await expect(summary).toContainText("(written by the local assistant from the file facts)");

  const sent = JSON.parse(seen.find((r) => r.path === "/v1/describe")!.body);
  expect(Object.keys(sent)).toEqual(["facts"]);
  expect(sent.facts).toEqual({
    format: "WhatsApp export",
    kind_of_writing: "Text messages",
    kind_of_writing_checked: false,
    n_accounts: 2,
    n_messages: 30,
    account_message_counts: [22, 8],
    first_message_date: "2024-04-11",
    last_message_date: "2024-04-30",
  });
  const raw = seen.find((r) => r.path === "/v1/describe")!.body;
  expect(raw).not.toContain("Ana Vale");
  expect(raw).not.toContain("tipline");
});

test("describe: a rejected sentence shows the template, labelled as not the assistant's", async ({ page }) => {
  await mockApi(page, {
    status: 200,
    body: { sentence: "WhatsApp export with 2 accounts and 30 messages.", source: "template", rejected_because: ["claim_language"] },
  });
  await addFile(page);
  await expect(page.getByTestId("file-summary")).toContainText("not written by the assistant");
});

test("describe: assistant off shows nothing extra", async ({ page }) => {
  const seen = await mockApi(page, { status: 503, body: { code: "agent_unavailable", message: "No local agent is configured." } });
  await addFile(page);
  await expect(page.getByText("Covers", { exact: true })).toBeVisible();
  expect(seen.some((r) => r.path === "/v1/describe")).toBe(true);
  await expect(page.getByTestId("file-summary")).toHaveCount(0);
  await expect(page.getByText("Summary", { exact: true })).toHaveCount(0);
});

test("alternatives: a blocked pair suggests known writing of the same kind; picking one fixes it", async ({ page }) => {
  await page.goto("/mock/workspace");
  const compare = page.getByRole("button", { name: "Compare", exact: true });
  await page.getByRole("button", { name: /harbor-crew\.json/ }).click();
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  await page.getByRole("button", { name: /osei-sent\.mbox/ }).click();
  await page.getByRole("button", { name: "Use kofi.osei@example.org as known writing" }).click();
  await expect(page.getByText(/Different kinds of writing/)).toBeVisible();

  const alt = page.getByTestId("alternatives");
  await expect(alt).toContainText("Known writing that would pass these checks");
  const options = alt.getByRole("list").getByRole("button");
  await expect(options).toHaveText(["wrenfield", "mothlight", "dovetail"]);
  await expect(alt).toContainText("in E1, harbor-crew.json, 412 messages");
  // No API to word them here: the fixed lines, with no assistant label.
  await expect(page.getByTestId("alternatives-worded")).toHaveCount(0);

  // Keyboard: focus the suggestion and press Enter.
  await page.getByRole("button", { name: "Use wrenfield in E1 as known writing" }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("alternatives")).toHaveCount(0);
  await expect(compare).toBeEnabled();
  await expect(compare).toBeFocused();
  await expect(page.locator("section[aria-labelledby='q-title']")).toContainText("wrenfield");
});

test("alternatives: when no known writing would pass, questioned options say they change the question", async ({ page }) => {
  await page.goto("/mock/workspace");
  await page.getByRole("button", { name: /osei-sent\.mbox/ }).click();
  await page.getByRole("button", { name: "Use kofi.osei@example.org as questioned writing" }).click();
  await page.getByRole("button", { name: /harbor-crew\.json/ }).click();
  await page.getByRole("button", { name: "Use wrenfield as known writing" }).click();
  const alt = page.getByTestId("alternatives");
  await expect(alt).toContainText("this changes the question");
  await expect(alt.getByRole("list").getByRole("button")).toHaveText(["k_osei", "mothlight", "dovetail"]);
});

type PhrasingLine = { id: string; text: string; keep: string[] };

/** Blocks the pair as in the test above, with /v1/alternatives-phrasing answered by `answer`. */
async function blockedWithPhrasing(page: Page, answer: (lines: PhrasingLine[]) => unknown): Promise<string[]> {
  const sent: string[] = [];
  await page.route("**/v1/alternatives-phrasing", async (route) => {
    const body = route.request().postData() ?? "";
    sent.push(body);
    const lines = (JSON.parse(body) as { options: PhrasingLine[] }).options;
    await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(answer(lines)) });
  });
  await page.goto("/mock/workspace");
  await page.getByRole("button", { name: /harbor-crew\.json/ }).click();
  await page.getByRole("button", { name: "Use k_osei as questioned writing" }).click();
  await page.getByRole("button", { name: /osei-sent\.mbox/ }).click();
  await page.getByRole("button", { name: "Use kofi.osei@example.org as known writing" }).click();
  await expect(page.getByText(/Different kinds of writing/)).toBeVisible();
  return sent;
}

test("alternatives: the assistant's order and wording are shown, labelled; no account names are sent", async ({ page }) => {
  const sent = await blockedWithPhrasing(page, (lines) => ({
    options: [...lines].reverse().map((l) => ({ id: l.id, text: `${l.keep[2]} messages in ${l.keep[0]} (${l.keep[1]})` })),
    phrasing: "assistant",
    phrasing_rejected_because: [],
    note: "Wording only.",
  }));
  const alt = page.getByTestId("alternatives");
  await expect(alt.getByRole("list").getByRole("button")).toHaveText(["dovetail", "mothlight", "wrenfield"]);
  await expect(alt).toContainText("wrenfield 412 messages in E1 (harbor-crew.json)");
  await expect(page.getByTestId("alternatives-worded")).toHaveText(
    "Ordered and reworded by the local assistant. The suggestions themselves come from fixed checks.",
  );
  // The fixed intro and the buttons' names don't change.
  await expect(alt).toContainText("Use one only if you know the candidate wrote it");
  await expect(page.getByRole("button", { name: "Use wrenfield in E1 as known writing" })).toBeVisible();

  const body = JSON.parse(sent[0]);
  expect(body.side).toBe("known");
  expect(body.options[0]).toEqual({
    id: "a",
    text: "in E1, harbor-crew.json, 412 messages",
    keep: ["E1", "harbor-crew.json", "412"],
  });
  for (const name of ["wrenfield", "mothlight", "dovetail", "k_osei", "kofi.osei"]) expect(sent[0]).not.toContain(name);
});

test("alternatives: rejected assistant wording keeps the fixed lines, unlabelled", async ({ page }) => {
  await blockedWithPhrasing(page, (lines) => ({
    options: lines.map((l) => ({ id: l.id, text: l.text })),
    phrasing: "deterministic",
    phrasing_rejected_because: ["claim_language"],
    note: "Wording only.",
  }));
  const alt = page.getByTestId("alternatives");
  await expect(alt.getByRole("list").getByRole("button")).toHaveText(["wrenfield", "mothlight", "dovetail"]);
  await expect(alt).toContainText("in E1, harbor-crew.json, 412 messages");
  await expect(page.getByTestId("alternatives-worded")).toHaveCount(0);
});

test("alternatives: an answer that drops an alternative is not used, even labelled assistant", async ({ page }) => {
  const sent = await blockedWithPhrasing(page, (lines) => ({
    options: lines.slice(1).map((l) => ({ id: l.id, text: `${l.keep[2]} messages in ${l.keep[0]}` })),
    phrasing: "assistant",
    phrasing_rejected_because: [],
    note: "Wording only.",
  }));
  await expect.poll(() => sent.length).toBeGreaterThan(0);
  const alt = page.getByTestId("alternatives");
  await expect(alt.getByRole("list").getByRole("button")).toHaveText(["wrenfield", "mothlight", "dovetail"]);
  await expect(alt).toContainText("in E1, harbor-crew.json, 412 messages");
  await expect(page.getByTestId("alternatives-worded")).toHaveCount(0);
});
