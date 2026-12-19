import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { defineConfig, devices } from "@playwright/test";
import { API_PORT, E2E_PORT as PORT, LIVE_API, LIVE_API_DIR } from "./e2e/liveApi";

// RP12: every spec that talks to the live API (it mentions LIVE_API) shares ONE single-process
// API. Its CPU-bound handlers (reuse search, comparison fits, writing features) hold the GIL, so
// running those specs next to the ~30 mocked ones, on a loaded machine, queues cheap reads behind
// them until an expectation times out. The mocked specs therefore run first, in parallel, and the
// live specs after them, in their own project. Derived from the files so a new live spec is
// picked up without editing this list.
const E2E_DIR = join(__dirname, "e2e");
const LIVE_SPECS = readdirSync(E2E_DIR)
  .filter((f) => f.endsWith(".spec.ts") && readFileSync(join(E2E_DIR, f), "utf8").includes("LIVE_API"))
  .sort();

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: true,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: `http://127.0.0.1:${PORT}`, trace: "retain-on-failure" },
  projects: [
    { name: "chromium", testIgnore: LIVE_SPECS, use: { ...devices["Desktop Chrome"] } },
    { name: "chromium-live", testMatch: LIVE_SPECS, dependencies: ["chromium"], use: { ...devices["Desktop Chrome"] } },
  ],
  webServer: [
    {
      // Production build so the smoke test exercises what ships.
      command: `npm run build && npx next start -H 127.0.0.1 -p ${PORT}`,
      url: `http://127.0.0.1:${PORT}`,
      env: { NEXT_PUBLIC_API_BASE_URL: LIVE_API },
      timeout: 240_000,
      reuseExistingServer: false,
    },
    {
      // T10: the real API for e2e/workflow.spec.ts (fixture smoke profile, synthetic data, offline).
      command: `uv run --frozen --offline python ../../scripts/e2e_live_api.py --port ${API_PORT} --origin http://127.0.0.1:${PORT} --dir "${LIVE_API_DIR}"`,
      url: `${LIVE_API}/v1/health/live`,
      timeout: 180_000,
      reuseExistingServer: false,
    },
  ],
});
