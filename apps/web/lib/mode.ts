import { HttpApiClient, type ApiClient } from "./api/client";
import { DemoApiClient } from "./demo/client";

/** "demo" is only ever selected by the /demo/* routes. */
export type Mode = "live" | "demo";

let live: ApiClient | undefined;
let demo: ApiClient | undefined;

export function clientFor(mode: Mode): ApiClient {
  if (mode === "demo") return (demo ??= new DemoApiClient());
  return (live ??= new HttpApiClient());
}

export function basePath(mode: Mode): string {
  return mode === "demo" ? "/demo/compare" : "/compare";
}
