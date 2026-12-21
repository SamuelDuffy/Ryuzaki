// T10: where the app under test calls the API. The production build is made with
// NEXT_PUBLIC_API_BASE_URL set to this address, and the live workflow spec (workflow.spec.ts)
// gets a real API here (scripts/e2e_live_api.py: the fixture smoke profile on synthetic data).
// Every other spec mocks /v1 at this address.
import { spawn, type ChildProcess } from "node:child_process";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Page } from "@playwright/test";

export const E2E_PORT = Number(process.env.E2E_PORT ?? 3107);
export const API_PORT = Number(process.env.E2E_API_PORT ?? E2E_PORT + 10);
export const LIVE_API = `http://127.0.0.1:${API_PORT}`;
/** The live API's cases and audit trail (emptied when it starts). */
export const LIVE_API_DIR = join(tmpdir(), `ryuzaki-e2e-api-${API_PORT}`);

/** RP02: a second real API this spec owns, so it can be killed (SIGKILL, whole process group)
 *  and restarted over the same cases and audit trail without disturbing the shared one. The
 *  browser keeps calling LIVE_API; `forward(page)` routes those calls here. */
export async function startOwnApi(port: number) {
  const dir = join(tmpdir(), `ryuzaki-e2e-api-${port}`);
  const url = `http://127.0.0.1:${port}`;
  let child: ChildProcess | null = null;
  const start = async (keep: boolean) => {
    const args = ["run", "--frozen", "--offline", "python", "../../scripts/e2e_live_api.py", "--port", String(port)];
    args.push("--origin", `http://127.0.0.1:${E2E_PORT}`, "--dir", dir, ...(keep ? ["--keep"] : []));
    child = spawn("uv", args, { detached: true, stdio: "ignore" });
    // E2E_OWN_API_WAIT_S: a longer start-up wait on a loaded machine (default 150 s).
    const tries = Number(process.env.E2E_OWN_API_WAIT_S ?? 150) * 4;
    for (let k = 0; k < tries; k++) {
      try {
        if ((await fetch(`${url}/v1/health/live`)).ok) return;
      } catch {
        /* not up yet */
      }
      await new Promise((r) => setTimeout(r, 250));
    }
    throw new Error("own API did not start");
  };
  const kill = () => {
    if (child?.pid) process.kill(-child.pid, "SIGKILL");
    child = null;
  };
  await start(false);
  return {
    url,
    kill,
    restart: async () => {
      kill();
      await start(true);
    },
    forward: (page: Page) =>
      page.route(`${LIVE_API}/**`, (route) => route.continue({ url: route.request().url().replace(LIVE_API, url) })),
  };
}
