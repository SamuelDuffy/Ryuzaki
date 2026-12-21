// Gap 9 approval-aware automation, against the REAL API (scripts/e2e_live_api.py) and the real
// local runner (python -m ryuzaki_api.jobs_cli), synthetic bytes only:
// 1. The runner submits a job spec; Processing > Jobs shows it awaiting approval and the lab
//    manager approves it (binding the scope digest shown). The runner executes it, and running the
//    same command again resumes the same execution: one run, two exhibits.
// 2. A source changed after approval: the runner is refused and the spec shows as invalidated.
// 3. The throughput panels show stage latency, counts and the review queue with their sources.
// With CASE_SHOTS=<dir> it writes screenshots.
import { execFile } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { LIVE_API } from "./liveApi";
import { makeCase, shot } from "./caseWorkspace";

test.use({ viewport: { width: 1440, height: 900 } });
test.describe.configure({ timeout: 180_000 });

const ROOT = resolve(__dirname, "../../..");
const run = promisify(execFile);

async function cli(...args: string[]): Promise<{ code: number; out: Record<string, unknown> }> {
  const argv = ["run", "--frozen", "--offline", "python", "-m", "ryuzaki_api.jobs_cli", "--api", LIVE_API, ...args];
  try {
    const { stdout } = await run("uv", argv, { cwd: ROOT });
    return { code: 0, out: JSON.parse(stdout.trim().split("\n").pop()!) };
  } catch (e) {
    const err = e as { code: number; stdout: string };
    return { code: err.code, out: JSON.parse(err.stdout.trim().split("\n").pop()!) };
  }
}

async function requestInProgress(request: APIRequestContext, caseId: string) {
  const base = `${LIVE_API}/v1/cases/${caseId}/lab/requests`;
  let out = await (await request.post(base, { data: { requester: "Synthetic unit", question: "Synthetic question" } })).json();
  for (const [to, role, extra] of [
    ["accepted", "lab_manager", {}],
    ["assigned", "lab_manager", { assignee: "Examiner Synth" }],
    ["in_progress", "examiner", {}],
  ] as const) {
    const r = await request.post(`${base}/R1/transitions`, { data: { base_revision: out.request.revision, to_state: to, actor_role: role, ...extra } });
    expect(r.ok()).toBeTruthy();
    out = await r.json();
  }
}

function folder(tag: string, files: Record<string, string>) {
  const dir = mkdtempSync(join(tmpdir(), `ryuzaki-jobs-${tag}-`));
  for (const [name, text] of Object.entries(files)) writeFileSync(join(dir, name), text);
  return dir;
}

test("job spec: approve in Jobs, run, resume once, invalidate on a changed source", async ({ page, request }) => {
  const stamp = Date.now();
  const caseId = await makeCase(request, [], `Automation ${stamp} (synthetic)`);
  await requestInProgress(request, caseId);
  const dir = folder("a", { "one.bin": `synthetic one ${stamp}`, "two.bin": `synthetic two ${stamp}` });

  const sub = await cli("submit", "--case", caseId, "--request", "R1", dir);
  expect(sub.code).toBe(0);
  expect(sub.out.approval_state).toBe("awaiting_approval");

  await page.goto("/lab/jobs");
  const row = page.locator(`tr[data-spec="${caseId}/J1"]`);
  await expect(row).toContainText("Awaiting approval");
  await expect(row).toContainText(String(sub.out.scope_digest).slice(0, 12));
  // Not approved: the runner is refused.
  const early = await cli("run", "--case", caseId, "--spec", "J1", "--wait", "0", dir);
  expect(early.code).toBe(1);
  expect(early.out.code).toBe("spec_not_approved");
  await shot(page, "automation-awaiting-approval", page.getByRole("heading", { name: "Job specs" }));
  await row.getByRole("button", { name: "Approve as lab manager" }).click();
  await expect(row).toContainText("Approved");
  await expect(row).toContainText("lab manager");

  const first = await cli("run", "--case", caseId, "--spec", "J1", "--wait", "60", dir);
  expect(first.out.status).toBe("succeeded");
  expect(first.out.run_id).toBe("P1");
  const again = await cli("run", "--case", caseId, "--spec", "J1", "--wait", "60", dir);
  expect(again.code).toBe(0);
  expect(again.out.replayed).toBe(true);
  expect((again.out.output as { exhibit_ids: string[] }).exhibit_ids).toEqual(["E1", "E2"]);
  const req = await (await request.get(`${LIVE_API}/v1/cases/${caseId}/lab/requests/R1`)).json();
  expect(req.runs).toHaveLength(1);

  // A second spec whose source changes after approval.
  const dir2 = folder("b", { "three.bin": `synthetic three ${stamp}` });
  const sub2 = await cli("submit", "--case", caseId, "--request", "R1", dir2);
  expect(sub2.out.spec_id).toBe("J2");
  await page.reload();
  const row2 = page.locator(`tr[data-spec="${caseId}/J2"]`);
  await row2.getByRole("button", { name: "Approve as lab manager" }).click();
  await expect(row2).toContainText("Approved");
  writeFileSync(join(dir2, "three.bin"), `changed after approval ${stamp}`);
  const refused = await cli("run", "--case", caseId, "--spec", "J2", "--wait", "0", dir2);
  expect(refused.code).toBe(1);
  expect(refused.out.code).toBe("approval_invalidated");

  await page.reload();
  await expect(row).toContainText("Succeeded");
  await expect(row).toContainText("2 of 2 (P1)");
  await expect(row2).toContainText("Invalidated");
  await expect(row2).toContainText("source changed");
  await shot(page, "automation-specs", page.getByRole("heading", { name: "Job specs" }));

  // Throughput with its sources.
  const upload = page.locator('tr[data-stage="upload"]');
  await expect(upload).toContainText("Audit trail: intake_batch_opened to intake_item_stored");
  await expect(page.locator('tr[data-stage="approval_wait"]')).toContainText("job_spec_submitted to job_spec_approved");
  await expect(page.locator('tr[data-failure="source_changed"]')).toContainText("Approval invalidated");
  await expect(page.locator('tr[data-count="executions/resumed"]')).toBeVisible();
  await expect(page.locator('tr[data-metric="open"]')).toContainText("Lead reviews");
  await shot(page, "automation-throughput", page.getByRole("heading", { name: "Stage latency" }));
});
