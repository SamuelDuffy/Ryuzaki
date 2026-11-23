// Generates lib/api/schema.d.ts from the API's OpenAPI spec.
// Prefers the real spec emitted by apps/api (W1-G); falls back to the
// hand-written provisional spec until that file exists.
import { existsSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const real = join(root, "..", "api", "openapi.json");
const provisional = join(root, "lib", "api", "openapi.provisional.json");
const input = existsSync(real) ? real : provisional;
if (input === provisional) {
  console.warn("gen:api: ../api/openapi.json not found; using lib/api/openapi.provisional.json");
}
execFileSync(
  process.execPath,
  [
    join(root, "node_modules", "openapi-typescript", "bin", "cli.js"),
    input,
    "-o",
    join(root, "lib", "api", "schema.d.ts"),
  ],
  { stdio: "inherit" },
);
