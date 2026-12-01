import { expect, test, type Page } from "@playwright/test";

// F7a "Review removed text", against mocked /v1 routes. All names and text are synthetic.
const PREVIEW = {
  format: "whatsapp",
  parser_version: "t",
  sha256: "cd".repeat(32),
  n_bytes: 900,
  n_messages: 30,
  n_unparsed_lines: 2,
  excluded_reason_counts: { bot: 4, media: 1 },
  speakers: [{ speaker: "Ana Vale", n_messages: 30, n_tokens: 300 }],
  warnings: [],
};
const REMOVED = {
  groups: [
    {
      reason: "bot",
      label: "Bot messages",
      scope: "message",
      count: 4,
      has_examples: true,
      examples: [
        { position: 3, speaker: "Helper [bot]", timestamp_utc: "2026-01-01T10:00:00Z", text: "synthetic reminder one", truncated: false },
        { position: 9, speaker: "Helper [bot]", timestamp_utc: null, text: "synthetic reminder two", truncated: true },
      ],
    },
    {
      reason: "quoted_lines",
      label: "Quoted lines (starting with >)",
      scope: "part",
      count: 1,
      has_examples: true,
      examples: [{ position: 5, speaker: "Ana Vale", timestamp_utc: null, text: "> synthetic quoted line", truncated: false }],
    },
    {
      reason: "not_read",
      label: "Lines or items skipped while reading the file",
      scope: "item",
      count: 2,
      has_examples: false,
      examples: [],
    },
  ],
};

type Seen = { path: string; body: string };

async function mockApi(page: Page) {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const r = { path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (data: unknown) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(data) });
    if (r.path === "/v1/models") return ok({ models: [] });
    if (r.path === "/v1/parse-preview") return ok(PREVIEW);
    if (r.path === "/v1/removed-sample") return ok(REMOVED);
    if (r.path === "/v1/cases") return ok({ cases: [] });
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  return seen;
}

test("demo file: the section opens with a caution, has nothing to show, and closes", async ({ page }) => {
  const seen = await mockApi(page);
  await page.goto("/mock/workspace");
  const detail = page.locator("#file-detail");
  const toggle = detail.getByRole("button", { name: "Review removed text" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await expect(detail.getByRole("heading", { name: "Removed text" })).toHaveCount(0);

  await toggle.click();
  await expect(detail.getByRole("heading", { name: "Removed text" })).toBeFocused();
  const open = detail.getByRole("button", { name: "Hide removed text" }).first();
  await expect(open).toHaveAttribute("aria-expanded", "true");
  await expect(open).toHaveAttribute("aria-controls", "removed-text");
  await expect(detail.getByText("Reading removed text can sway your view of the writing.", { exact: false })).toBeVisible();
  await expect(detail.getByText("Demo files have no removed text to show.")).toBeVisible();
  expect(seen.some((x) => x.path === "/v1/removed-sample")).toBe(false);

  // The Hide button at the end of the section closes it and returns focus to the toggle.
  await detail.locator("#removed-text").getByRole("button", { name: "Hide removed text" }).click();
  await expect(detail.getByRole("heading", { name: "Removed text" })).toHaveCount(0);
  await expect(toggle).toBeFocused();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});

test("uploaded file: removed text is fetched on request, listed by reason, and dropped on hide", async ({ page }) => {
  const seen = await mockApi(page);
  await page.goto("/mock/workspace");
  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  const detail = page.locator("#file-detail");
  await expect(detail.getByText("Left out: 4 bot, 1 media", { exact: false })).toBeVisible();
  expect(seen.some((x) => x.path === "/v1/removed-sample")).toBe(false);

  await detail.getByRole("button", { name: "Review removed text" }).click();
  const section = detail.locator("#removed-text");
  await expect(section.getByText("Bot messages:")).toBeVisible();
  await expect(section.getByText("4 messages")).toBeVisible();
  await expect(section.getByText("cut from 1 message")).toBeVisible();
  await expect(section.getByText("2 lines or items")).toBeVisible();
  // Examples stay hidden until asked for; skipped items have none.
  await expect(section.getByText("synthetic reminder one")).toHaveCount(0);
  await expect(section.getByRole("button", { name: /examples/ })).toHaveCount(2);
  const req = seen.find((x) => x.path === "/v1/removed-sample")!;
  expect(req.body).toMatch(/name="n"\r?\n\r?\n3/);
  // No account chosen in this file: the whole file, examples spread across it.
  expect(req.body).not.toMatch(/name="speaker"/);
  expect(req.body).toMatch(/name="spread"\r?\n\r?\ntrue/);
  await expect(section.getByRole("button", { name: "Whole file" })).toHaveCount(0);
  // Not in a saved case: the page says the viewing isn't recorded, and nothing is sent to record.
  await expect(section.getByText("Not recorded: this file isn’t in a saved case.")).toBeVisible();
  expect(req.body).not.toMatch(/name="case_id"/);
  // One short status line instead of a live region over the whole list.
  await expect(section.getByRole("status")).toHaveText(/^Loaded: \d+ kinds? of removed text$/);
  await expect(section.locator("[aria-live]")).toHaveCount(0);

  const show = section.getByRole("button", { name: "Show examples: Bot messages" });
  await expect(show).toHaveAttribute("aria-expanded", "false");
  await show.click();
  const hideExamples = section.getByRole("button", { name: "Hide examples: Bot messages" });
  await expect(hideExamples).toHaveAttribute("aria-expanded", "true");
  await expect(hideExamples).toBeFocused();
  await expect(section.getByText("synthetic reminder one")).toBeVisible();
  await expect(section.getByText("2 of 4, spread across the file.")).toBeVisible();
  await expect(section.getByText("Helper [bot], 1 Jan 2026, 10:00 UTC")).toBeVisible();
  await expect(section.getByText("(cut short)")).toBeVisible();
  await expect(section.getByText("> synthetic quoted line")).toHaveCount(0);

  // Closing drops the text; opening again asks the service again.
  const toggle = detail.getByRole("button", { name: "Hide removed text" }).first();
  await toggle.click();
  await expect(detail.getByText("synthetic reminder one")).toHaveCount(0);
  await expect(detail.getByRole("button", { name: "Review removed text" })).toBeFocused();
  await detail.getByRole("button", { name: "Review removed text" }).click();
  await expect(section.getByText("Bot messages:")).toBeVisible();
  await expect(section.getByText("synthetic reminder one")).toHaveCount(0);
  expect(seen.filter((x) => x.path === "/v1/removed-sample")).toHaveLength(2);

  // Another file shows it closed.
  await page.getByRole("button", { name: /osei-sent\.mbox/ }).click();
  await expect(detail.getByRole("heading", { name: "Removed text" })).toHaveCount(0);
});

const speakerOf = (body: string) => body.match(/name="speaker"\r?\n\r?\n([^\r\n]*)/)?.[1] ?? null;

test("uploaded file with chosen accounts: removed text of those accounts, widened on request", async ({ page }) => {
  const seen = await mockApi(page);
  await page.goto("/mock/workspace");
  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  await page.getByRole("button", { name: "Use Ana Vale as questioned writing" }).click();
  const detail = page.locator("#file-detail");
  await detail.getByRole("button", { name: "Review removed text" }).click();
  const section = detail.locator("#removed-text");
  await expect(section.getByText("Showing: Ana Vale (questioned writing).")).toBeVisible();
  await expect(section.getByRole("status")).toHaveText(/^Loaded:/);
  const asked = () => seen.filter((x) => x.path === "/v1/removed-sample");
  expect(asked()).toHaveLength(1);
  expect(speakerOf(asked()[0].body)).toBe("Ana Vale");
  expect(asked()[0].body).toMatch(/name="spread"\r?\n\r?\ntrue/);
  await expect(section.getByText("What Ryuzaki leaves out of this account.", { exact: false })).toBeVisible();

  // "Whole file" widens it: one request without an account; the button narrows it back.
  const widen = section.getByRole("button", { name: "Whole file" });
  await widen.click();
  await expect(section.getByText("Showing: the whole file.")).toBeVisible();
  const narrow = section.getByRole("button", { name: "Chosen account only" });
  await expect(narrow).toBeFocused();
  await expect.poll(() => asked().length).toBe(2);
  expect(speakerOf(asked()[1].body)).toBeNull();
  await narrow.click();
  await expect.poll(() => asked().length).toBe(3);
  expect(speakerOf(asked()[2].body)).toBe("Ana Vale");
});

test("both chosen accounts in one file: one request per account, each shown under its name", async ({ page }) => {
  const seen: Seen[] = [];
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const r = { path: new URL(req.url()).pathname, body: req.postData() ?? "" };
    seen.push(r);
    const ok = (data: unknown) =>
      route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(data) });
    if (r.path === "/v1/models") return ok({ models: [] });
    if (r.path === "/v1/parse-preview")
      return ok({ ...PREVIEW, speakers: [...PREVIEW.speakers, { speaker: "Ben Ruiz", n_messages: 30, n_tokens: 300 }] });
    if (r.path === "/v1/removed-sample") return ok(speakerOf(r.body) === "Ben Ruiz" ? { groups: [] } : REMOVED);
    if (r.path === "/v1/cases") return ok({ cases: [] });
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
  await page.goto("/mock/workspace");
  await page.locator('input[type="file"]').setInputFiles({ name: "tipline.txt", mimeType: "text/plain", buffer: Buffer.from("x") });
  await expect(page.getByText("Added E7.")).toBeVisible();
  await page.getByRole("button", { name: "Use Ana Vale as questioned writing" }).click();
  await page.getByRole("button", { name: "Use Ben Ruiz as known writing" }).click();
  const detail = page.locator("#file-detail");
  await detail.getByRole("button", { name: "Review removed text" }).click();
  const section = detail.locator("#removed-text");
  await expect(section.getByText("Showing: Ana Vale (questioned writing) and Ben Ruiz (known writing).")).toBeVisible();
  await expect(section.getByRole("status")).toHaveText(/^Loaded:/);
  const asked = seen.filter((x) => x.path === "/v1/removed-sample");
  expect(asked.map((x) => speakerOf(x.body))).toEqual(["Ana Vale", "Ben Ruiz"]);
  await expect(section.getByRole("list", { name: "Removed text by reason: Ana Vale" })).toBeVisible();
  await expect(section.getByText("Ben Ruiz (known writing)", { exact: true })).toBeVisible();
  await expect(section.getByText("Nothing was removed.", { exact: true })).toBeVisible();
  await expect(section.getByRole("button", { name: "Whole file" })).toBeVisible();
  await section.getByRole("button", { name: "Whole file" }).click();
  await expect(section.getByRole("button", { name: "Chosen accounts only" })).toBeVisible();
});
