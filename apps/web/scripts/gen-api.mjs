// Generates lib/api/schema.d.ts from the API's committed OpenAPI spec (apps/api/openapi.json).
import { execFileSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
execFileSync(
  process.execPath,
  [
    join(root, "node_modules", "openapi-typescript", "bin", "cli.js"),
    join(root, "..", "api", "openapi.json"),
    "-o",
    join(root, "lib", "api", "schema.d.ts"),
  ],
  { stdio: "inherit" },
);
