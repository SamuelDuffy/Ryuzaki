// T10: where the app under test calls the API. The production build is made with
// NEXT_PUBLIC_API_BASE_URL set to this address, and the live workflow spec (workflow.spec.ts)
// gets a real API here (scripts/e2e_live_api.py: the fixture smoke profile on synthetic data).
// Every other spec mocks /v1 at this address.
import { tmpdir } from "node:os";
import { join } from "node:path";

export const E2E_PORT = Number(process.env.E2E_PORT ?? 3107);
export const API_PORT = Number(process.env.E2E_API_PORT ?? E2E_PORT + 10);
export const LIVE_API = `http://127.0.0.1:${API_PORT}`;
/** The live API's cases and audit trail (emptied when it starts). */
export const LIVE_API_DIR = join(tmpdir(), `ryuzaki-e2e-api-${API_PORT}`);
