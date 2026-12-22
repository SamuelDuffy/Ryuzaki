// ai-model-agent: choosing the investigation agent in Findings > Leads, against the REAL API.
// Without a configured model (the shared live API) the local model option is disabled and says
// so, with a link to Settings > Models and tools. With one (an own API whose model endpoint is a
// deterministic fake runtime started here: scripted tool calls, no real model) a local model job
// runs from the form, and its lead stays withheld as a draft. Synthetic Harbour demo case; the
// search term is read from the fixture, never written here. RP_GALLERY=<dir> writes screenshots.
import { readFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { LIVE_API, startOwnApi } from "./liveApi";
import { FIX } from "./caseWorkspace";

test.use({ viewport: { width: 1280, height: 900 } });
test.describe.configure({ mode: "serial", timeout: 240_000 });

const DIR = join(FIX, "harbour_demo");
type Exhibit = { filename: string; media_type: string; mapping: Record<string, string> | null };
const EXP = JSON.parse(readFileSync(join(DIR, "expected.json"), "utf8")) as { exhibits: Record<string, Exhibit> };
const GALLERY = process.env.RP_GALLERY;
const OWN_API_PORT = Number(process.env.E2E_AGENT_API_PORT ?? 1771);
const MODEL_PORT = Number(process.env.E2E_FAKE_MODEL_PORT ?? 1772);
const REVISION = "0123456789abcdef0123456789abcdef01234567";

function texts(fid: "E1" | "E2"): string[] {
  const doc = JSON.parse(readFileSync(join(DIR, EXP.exhibits[fid]!.filename), "utf8")) as { messages: Record<string, unknown>[] };
  const key = fid === "E1" ? "content" : "text";
  return doc.messages.map((m) => m[key]).filter((t): t is string => typeof t === "string");
}

/** The same term as case-investigation.spec.ts (most frequent 7+ letter word in E1 and E2). */
function term(): string {
  const count = (fid: "E1" | "E2") => {
    const c = new Map<string, number>();
    for (const t of texts(fid)) for (const w of t.match(/[A-Za-z]{7,}/g) ?? []) c.set(w.toLowerCase(), (c.get(w.toLowerCase()) ?? 0) + 1);
    return c;
  };
  const a = count("E1");
  const b = count("E2");
  const both = [...a].filter(([w]) => b.has(w)).map(([w, n]) => [w, n + (b.get(w) ?? 0)] as const);
  both.sort((x, y) => y[1] - x[1] || (x[0] < y[0] ? -1 : 1));
  return both[0]![0];
}

async function shot(page: Page, name: string) {
  if (!GALLERY) return;
  await page.waitForTimeout(200);
  await page.screenshot({ path: join(GALLERY, `${name}.png`), fullPage: false });
}

async function seedDemo(request: APIRequestContext, api: string): Promise<string> {
  const made = await request.post(`${api}/v1/cases`, { data: { name: "Harbour Dispatch demo (synthetic)" } });
  expect(made.status()).toBe(201);
  const caseId = (await made.json()).case_id as string;
  for (const [fileId, ex] of Object.entries(EXP.exhibits)) {
    const multipart: Record<string, string | { name: string; mimeType: string; buffer: Buffer }> = {
      file_id: fileId,
      file: { name: ex.filename, mimeType: ex.media_type, buffer: readFileSync(join(DIR, ex.filename)) },
    };
    if (ex.mapping) Object.assign(multipart, { mapping: JSON.stringify(ex.mapping), mapping_source: "examiner" });
    const r = await request.post(`${api}/v1/cases/${caseId}/files`, { multipart });
    expect(r.status()).toBe(201);
  }
  return caseId;
}

// -- the fake runtime: search the job's query, then submit one lead citing the distinct hits ----

type Msg = { role: string; content: string };
type Table = { columns: string[]; rows: unknown[][] };

function reply(body: { messages: Msg[] }) {
  const results = body.messages.filter((m) => m.role === "tool").map((m) => JSON.parse(m.content) as Record<string, unknown>);
  const call = (name: string, args: unknown) => ({ id: "c0", type: "function", function: { name, arguments: JSON.stringify(args) } });
  if (!results.length) return call("search", { query: term() });
  const table = ((results[0]!.untrusted_data as Record<string, unknown>).hits ?? { columns: [], rows: [] }) as Table;
  const hits = table.rows.map((r) => Object.fromEntries(table.columns.map((c, i) => [c, r[i]])) as Record<string, string>);
  const distinct = [...new Map(hits.map((h) => [h.text_id, h])).values()];
  const exhibits = [...new Set(distinct.map((h) => h.exhibit))].sort();
  return call("submit_leads", {
    leads: [
      {
        hypothesis: "The query matches distinct texts in more than one exhibit.",
        claim: { kind: "term_match", subjects: [{ type: "query", index: 1 }, ...exhibits.map((f) => ({ type: "exhibit", file_id: f }))] },
        status: "draft",
        supporting: distinct.map((h) => ({ artifact_id: h.artifact_id, field: "text" })),
        contrary: [],
        contrary_search: [results[0]!.call],
        uncertainty: "A term match shows where words occur, not what they mean.",
        alternative_explanation: "The texts may quote one passage.",
        discriminator: "Open each original and check whether they describe one event.",
      },
    ],
  });
}

// The own API installs synthetic weights at this revision under its --dir (e2e_live_api.py);
// the fake answers llama.cpp's detection and pin check as if it had loaded them.
const SERVED = "synthetic-e2e-investigator";
const WEIGHTS = join(tmpdir(), `ryuzaki-e2e-api-${OWN_API_PORT}`, "models", "synthetic-org--E2E-Investigator-GGUF", REVISION, "model.gguf");

function startFakeModel(): Promise<Server> {
  const server = createServer((req, res) => {
    res.setHeader("Content-Type", "application/json");
    if (req.method === "GET") {
      const routes: Record<string, unknown> = {
        "/health": { status: "ok" },
        "/props": { build_info: "fake-e2e", model_path: WEIGHTS },
        "/v1/models": { object: "list", data: [{ id: SERVED }] },
      };
      const body = routes[req.url ?? ""];
      res.statusCode = body ? 200 : 404;
      res.end(JSON.stringify(body ?? { error: "not found" }));
      return;
    }
    let raw = "";
    req.on("data", (c: Buffer) => (raw += c.toString("utf8")));
    req.on("end", () => {
      const tc = reply(JSON.parse(raw) as { messages: Msg[] });
      res.end(
        JSON.stringify({
          model: SERVED,
          choices: [{ index: 0, message: { role: "assistant", content: "", tool_calls: [tc] }, finish_reason: "tool_calls" }],
          usage: { prompt_tokens: 1, completion_tokens: 1 },
        }),
      );
    });
  });
  return new Promise((ok) => server.listen(MODEL_PORT, "127.0.0.1", () => ok(server)));
}

let fakeModel: Server | null = null;
let own: Awaited<ReturnType<typeof startOwnApi>> | null = null;

test.afterAll(async () => {
  own?.kill();
  await new Promise((ok) => (fakeModel ? fakeModel.close(() => ok(null)) : ok(null)));
});

test("without a configured model the local model agent is unavailable and points to Settings", async ({ page, request }) => {
  const caseId = await seedDemo(request, LIVE_API);
  await page.goto(`/case/${caseId}#leads`);
  const panel = page.getByTestId("investigation");
  await panel.getByRole("button", { name: "New job" }).click();
  const form = panel.getByRole("form", { name: "New investigation job" });
  const agent = form.getByRole("group", { name: "Agent" });
  await expect(agent.getByRole("radio", { name: /Search and rules baseline/ })).toBeChecked();
  await expect(agent.getByRole("radio", { name: /Local model/ })).toBeDisabled();
  await expect(agent).toContainText("Not configured.");
  await expect(agent.getByRole("link", { name: "Models and tools" })).toHaveAttribute("href", "/settings/models");
  await shot(page, "AIM-agent-unavailable");
});

test("a local model job runs from the form and its lead stays a withheld draft", async ({ page, request }) => {
  fakeModel = await startFakeModel();
  own = await startOwnApi(OWN_API_PORT, [
    "--investigation-model-endpoint",
    `http://127.0.0.1:${MODEL_PORT}`,
    "--investigation-model-revision",
    REVISION,
  ]);
  const caseId = await seedDemo(request, own.url);
  await own.forward(page);
  await page.goto(`/case/${caseId}#leads`);
  const panel = page.getByTestId("investigation");
  await panel.getByRole("button", { name: "New job" }).click();
  const form = panel.getByRole("form", { name: "New investigation job" });
  const agent = form.getByRole("group", { name: "Agent" });
  const local = agent.getByRole("radio", { name: /Local model/ });
  await expect(local).toBeEnabled({ timeout: 30_000 });
  await expect(agent).toContainText(`Available: revision ${REVISION.slice(0, 12)}`);
  await local.check();
  await form.getByLabel("Question").fill("Which exhibits mention it, and do they corroborate each other?");
  await form.getByLabel("Search queries (one per line, optional)").fill(term());
  await shot(page, "AIM-agent-choice");
  await form.getByRole("button", { name: "Create and run" }).click();

  const row = panel.getByRole("table", { name: "Investigation jobs" }).getByRole("row").nth(1);
  await expect(row.getByRole("cell", { name: /^Completed/ })).toBeVisible({ timeout: 60_000 });
  await expect(row.getByRole("cell", { name: "Local model local-model-agent-v1" })).toBeVisible();

  const lead = panel.getByRole("table", { name: /^Leads of job / }).getByRole("row", { name: /^L1 / });
  await expect(lead.getByRole("cell", { name: "Draft, not verified", exact: true })).toBeVisible();
  await lead.getByRole("cell").first().click();
  const inspector = page.getByRole("complementary", { name: "Inspector" });
  await expect(inspector.locator('[data-withheld="true"]')).toContainText("Interpretation withheld");
  await shot(page, "AIM-model-lead");
});
