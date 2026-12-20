// The message reader: opened from the bench, one tab per account, search, the whole chat in
// place, and it stays with you across the case pages (hidden on Research). Mocked API; synthetic.
import { expect, test, type Page } from "@playwright/test";

const SPEAKERS: Record<string, [string, number][]> = {
  "harbour-crew-discord.json": [["Bob", 70], ["Alice", 60]],
  "texts-bob25.txt": [["bob25", 55], ["Jo", 40]],
  "harbour-tips-telegram.json": [["bobby_tides", 40], ["nightjar", 40]],
};
type Sent = Record<string, string>;

/** Messages of a file: speakers alternate; each knows its index in the file and its account. */
function messages(name: string) {
  const [a, b] = SPEAKERS[name]!.map(([s]) => s);
  const per: Record<string, number> = {};
  return Array.from({ length: 30 }, (_, i) => {
    const speaker = (i % 3 === 2 ? b : a)!;
    per[speaker] = (per[speaker] ?? 0) + 1;
    const day = 1 + Math.floor(i / 10);
    return {
      index: i + 1,
      speaker,
      account_position: per[speaker],
      timestamp_utc: `2024-03-0${day}T1${i % 10}:00:00Z`,
      text: `${speaker} synthetic line ${i + 1}${i % 7 === 0 ? " about the ferry" : ""}`,
      truncated: false,
    };
  });
}

function fields(body: string): Sent {
  const out: Sent = {};
  for (const m of body.matchAll(/name="([^"]+)"\r\n\r\n([^\r]*)\r\n/g)) out[m[1]!] = m[2]!;
  return out;
}

async function mockApi(page: Page, sent: Sent[]) {
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const ok = (body: unknown) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
    const body = req.postData() ?? "";
    const name = Object.keys(SPEAKERS).find((n) => body.includes(`filename="${n}"`)) ?? "";
    if (path === "/v1/models") return ok({ models: [{ model_profile: "luar", is_mock: false, calibrated: true }] });
    if (path === "/v1/parse-preview")
      return ok({
        format: name.endsWith(".txt") ? "whatsapp" : "telegram", parser_version: "t", sha256: "ab".repeat(32), n_bytes: 10,
        n_messages: 100, n_unparsed_lines: 0, excluded_reason_counts: {}, warnings: [],
        speakers: SPEAKERS[name]!.map(([speaker, n]) => ({ speaker, n_messages: n, n_tokens: n * 8 })),
      });
    if (path === "/v1/account-messages") {
      const f = fields(body);
      sent.push(f);
      const all = messages(name).filter((m) => !f.speaker || m.speaker === f.speaker);
      const q = (f.query ?? "").toLowerCase();
      const matching = q ? all.filter((m) => m.text.toLowerCase().includes(q)) : all;
      const start = f.start_at ? matching.findIndex((m) => m.index >= Number(f.start_at)) : Number(f.offset ?? 0);
      const offset = start < 0 ? matching.length : start;
      return ok({ n_messages: all.length, n_matching: matching.length, offset, messages: matching.slice(offset, offset + Number(f.limit ?? 50)) });
    }
    if (path === "/v1/explain/messages") {
      sent.push({ ...fields(body), path });
      return ok(EXPLANATION);
    }
    return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });
}

const STRONG: Record<number, number> = { 4: 0.62, 7: 0.41, 11: -0.33 };
/** A mocked explanation: each side's account messages (indices in its file), a few strong ones. */
const scored = (speaker: string, name: string) =>
  messages(name)
    .filter((m) => m.speaker === speaker)
    .map((m) => ({
      index: m.index,
      contribution: STRONG[m.index] ?? ((m.index * 37) % 11 - 5) / 60,
    }));
const EXPLANATION = {
  status: "available",
  reason: null,
  method: "leave_one_out_luar_v1",
  units: "log10_lr_at_case_sizes",
  calibration_population: "synthetic population",
  decision: "SUPPORTS",
  log10_likelihood_ratio: 1.2,
  support_threshold_log10_lr: 0.59,
  known: scored("bob25", "texts-bob25.txt"),
  questioned: scored("bobby_tides", "harbour-tips-telegram.json"),
  top3_share: 0.41,
  rests_on_two: true,
  note: "synthetic",
};

async function pickPair(page: Page) {
  await page.goto("/compare");
  await page.getByRole("button", { name: "Load demo case" }).click();
  await expect(page.getByText("6 accounts in 3 files").first()).toBeVisible();
  const q = page.getByRole("region", { name: "Questioned writing" });
  await q.getByRole("searchbox").fill("tide");
  await q.getByRole("button", { name: /^bobby_tides / }).click();
  const k = page.getByRole("region", { name: "Known writer" });
  await k.getByRole("searchbox").fill("bob");
  await k.getByRole("button", { name: /^bob25 / }).click();
  return q;
}

test("reader: both sides open as tabs, search, whole chat in place, follows across pages", async ({ page }) => {
  const sent: Sent[] = [];
  await mockApi(page, sent);
  const q = await pickPair(page);
  await q.getByRole("button", { name: "Read bobby_tides’s messages" }).click();

  const reader = page.getByRole("complementary", { name: "Message reader" });
  await expect(reader.getByRole("tab")).toHaveText(["bobby_tides", "bob25"]);
  await expect(reader.getByRole("tab", { name: "bobby_tides" })).toHaveAttribute("aria-selected", "true");
  const open = () => reader.locator("section:not([hidden])");
  await expect(open().getByRole("heading", { name: "bobby_tides" })).toBeVisible();
  await expect(open().getByText("20 messages")).toBeVisible();
  await expect(open().getByText("bobby_tides synthetic line 1 about the ferry")).toBeVisible();
  expect(sent.at(-1)).toMatchObject({ speaker: "bobby_tides", offset: "0", limit: "50" });

  // Search runs over the whole account, and highlights the words.
  await open().getByRole("searchbox").fill("ferry");
  await expect(open().getByText("4 of 20 match")).toBeVisible();
  await expect(open().locator("mark").first()).toHaveText("ferry");
  expect(sent.at(-1)).toMatchObject({ speaker: "bobby_tides", query: "ferry" });

  // Ctrl/Cmd+F inside the reader goes to its search.
  await open().getByRole("heading", { name: "bobby_tides" }).click();
  await page.keyboard.press("ControlOrMeta+f");
  await expect(open().getByRole("searchbox")).toBeFocused();

  // A result opens in context: the search clears and that message is there, with its neighbours.
  await open().getByRole("button", { name: /bobby_tides synthetic line 22 about the ferry/ }).click();
  await expect(open().getByRole("searchbox")).toHaveValue("");
  await expect(open().getByText("20 messages")).toBeVisible();
  await expect(open().getByText("bobby_tides synthetic line 23", { exact: true })).toBeVisible();
  // Opened at that message (then the messages before it load above, for context).
  expect(sent.some((f) => f.speaker === "bobby_tides" && f.start_at === "22" && !f.query)).toBe(true);
  await expect(open().getByText("bobby_tides synthetic line 20", { exact: true })).toBeAttached();
  await open().getByRole("searchbox").fill("ferry");
  await expect(open().getByText("4 of 20 match")).toBeVisible();

  // The other tab keeps its own place; back again, the search is still there.
  await reader.getByRole("tab", { name: "bob25" }).click();
  await expect(open().getByRole("heading", { name: "bob25" })).toBeVisible();
  await reader.getByRole("tab", { name: "bobby_tides" }).click();
  await expect(open().getByRole("searchbox")).toHaveValue("ferry");
  await open().getByRole("searchbox").fill("");
  await expect(open().getByText("20 messages")).toBeVisible();

  // The whole chat: every speaker, the account in focus named in blue, asked without a speaker.
  await open().getByRole("button", { name: "Whole chat" }).click();
  await expect(open().getByRole("heading", { name: "Whole chat" })).toBeVisible();
  await expect(open().getByText("30 messages")).toBeVisible();
  await expect(open().getByText("nightjar synthetic line 3", { exact: true })).toBeVisible();
  // Asked without a speaker, starting where the account view was.
  expect(sent.some((f) => f.speaker === undefined && f.start_at !== undefined)).toBe(true);

  // Settings (and its Methods and validation pages) hide it; coming back shows the same tabs.
  await page.getByRole("navigation", { name: "Global" }).getByRole("link", { name: "Settings" }).click();
  await page.getByRole("navigation", { name: "Settings" }).getByRole("link", { name: "Methods and validation" }).click();
  await expect(page).toHaveURL(/\/research/);
  await expect(reader).toHaveCount(0);
  await page.getByRole("navigation", { name: "Global" }).getByRole("link", { name: "Cases" }).click();
  await page.getByRole("link", { name: "Compare outside a case" }).click();
  await expect(reader.getByRole("tab")).toHaveText(["bobby_tides", "bob25"]);

  // Escape closes it; closing the last tab removes it.
  await reader.focus();
  await page.keyboard.press("Escape");
  await expect(reader).toHaveCount(0);
});

test("reader: a pool file opens its whole chat; tabs close one by one", async ({ page }) => {
  const sent: Sent[] = [];
  await mockApi(page, sent);
  await pickPair(page);
  await page.getByRole("button", { name: "Read the whole chat in harbour-crew-discord.json" }).click();
  const reader = page.getByRole("complementary", { name: "Message reader" });
  await expect(reader.getByRole("tab", { name: "harbour-crew-discord.json" })).toHaveAttribute("aria-selected", "true");
  await expect(reader.getByRole("heading", { name: "Whole chat" })).toBeVisible();
  await expect(reader.getByRole("button", { name: "This account" })).toHaveCount(0);
  expect(sent.at(-1)?.speaker).toBeUndefined();
  await reader.getByRole("button", { name: "Close harbour-crew-discord.json" }).click();
  await expect(reader).toHaveCount(0);
});

test("reader: what drives the result, opt-in, tints messages and steps to the strongest", async ({ page }) => {
  const sent: Sent[] = [];
  await mockApi(page, sent);
  const q = await pickPair(page);
  await q.getByRole("button", { name: "Read bobby_tides’s messages" }).click();
  const reader = page.getByRole("complementary", { name: "Message reader" });
  const open = () => reader.locator("section:not([hidden])");
  await expect(open().getByText("20 messages")).toBeVisible();

  // Off by default: nothing asked, nothing tinted.
  const toggle = open().getByRole("switch", { name: "Show what drives the result" });
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  expect(sent.some((f) => f.path === "/v1/explain/messages")).toBe(false);
  await expect(open().locator('[title^="Toward"]')).toHaveCount(0);

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  // The request goes out after both files are read, so wait for it rather than racing it.
  await expect.poll(() => sent.some((f) => f.path === "/v1/explain/messages")).toBe(true);
  const asked = sent.find((f) => f.path === "/v1/explain/messages");
  expect(asked).toMatchObject({ speaker_a: "bob25", speaker_b: "bobby_tides", model_profile: "luar" });
  expect(asked?.case_id).toBeUndefined();
  await expect(open().getByRole("note")).toHaveText("This result rests on two messages.");
  await expect(open().getByText("Toward same writer")).toBeVisible();
  // Every scored message on the page is tinted, labelled by direction.
  await expect(open().locator('[title^="Toward"]')).toHaveCount(20);
  await expect(open().locator('[data-index="4"] [title^="Toward the same writer"]')).toBeVisible();
  await expect(open().locator('[data-index="11"] [title^="Toward a different writer"]')).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("reader-drive-questioned.png") });

  // Steps through the strongest, opening each in place.
  // Loaded messages are scrolled to; one not loaded reopens the view at it.
  await open().getByRole("button", { name: "Strongest", exact: true }).click();
  await expect(open().getByRole("button", { name: "Strongest 1/20" })).toBeVisible();
  await expect(open().locator('[data-index="4"]')).toBeInViewport();
  await open().getByRole("button", { name: "Next strongest" }).click();
  await expect(open().getByRole("button", { name: "Strongest 2/20" })).toBeVisible();
  await expect(open().locator('[data-index="7"]')).toBeInViewport();
  await open().getByRole("searchbox").fill("ferry");
  await expect(open().getByText("4 of 20 match")).toBeVisible();
  await open().getByRole("button", { name: "Previous strongest" }).click();
  await expect(open().getByRole("searchbox")).toHaveValue("");
  await expect(open().locator('[data-index="4"]')).toBeInViewport();
  expect(sent.some((f) => f.speaker === "bobby_tides" && f.start_at === "4" && !f.query)).toBe(true);

  // The other side of the pair shares the switch; turning it off clears the tints.
  await reader.getByRole("tab", { name: "bob25" }).click();
  await expect(open().getByRole("switch", { name: "Show what drives the result" })).toHaveAttribute("aria-checked", "true");
  await expect(open().locator('[title^="Toward"]').first()).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("reader-drive-known.png") });
  await open().getByRole("switch", { name: "Show what drives the result" }).click();
  await expect(open().locator('[title^="Toward"]')).toHaveCount(0);
  expect(sent.filter((f) => f.path === "/v1/explain/messages")).toHaveLength(1);
});
