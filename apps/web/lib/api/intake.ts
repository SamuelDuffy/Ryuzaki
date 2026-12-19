// RP02 intake queue: open a batch (one entry per file, with the browser's SHA-256), send each
// file's bytes, then read the batch back. Nothing here logs or stores file content.
import { ApiError, apiBaseUrl, request } from "./client";
import type { components } from "./schema";

export type IntakeBatch = components["schemas"]["IntakeBatchOut"];
export type IntakeItem = components["schemas"]["IntakeItemOut"];
export type IntakeRetry = Partial<components["schemas"]["IntakeRetryRequest"]>;

const base = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}/intake/batches`;

/** SHA-256 of a file, hex, from WebCrypto; null where WebCrypto is unavailable (the server
 *  still hashes what it receives). */
export async function sha256Hex(file: Blob): Promise<string | null> {
  if (typeof window === "undefined" || !window.isSecureContext) return null;
  const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export const intakeApi = {
  async open(caseId: string, files: File[]): Promise<IntakeBatch> {
    const items = await Promise.all(
      files.map(async (f) => ({ client_name: f.name.slice(-255) || "file", size: f.size, sha256: await sha256Hex(f) })),
    );
    return request("POST", base(caseId), { items });
  },

  list(caseId: string): Promise<{ batches?: IntakeBatch[] }> {
    return request("GET", base(caseId));
  },

  get(caseId: string, batchId: string): Promise<IntakeBatch> {
    return request("GET", `${base(caseId)}/${batchId}`);
  },

  /** One file's bytes as the request body (streamed by the browser, not multipart). */
  async upload(caseId: string, batchId: string, itemId: string, file: Blob): Promise<IntakeBatch> {
    let res: Response;
    try {
      res = await fetch(`${apiBaseUrl()}${base(caseId)}/${batchId}/items/${itemId}/content`, {
        method: "PUT",
        body: file,
        headers: { "Content-Type": "application/octet-stream" },
        credentials: "include",
      });
    } catch {
      throw new ApiError(0, "The file could not be sent. Is the Ryuzaki service running?");
    }
    if (!res.ok) {
      let data: { code?: string; message?: string } | null = null;
      try {
        data = await res.json();
      } catch {
        /* non-JSON error body */
      }
      throw new ApiError(res.status, data?.message ?? `API error ${res.status}`, data?.code ?? null);
    }
    return (await res.json()) as IntakeBatch;
  },

  retry(caseId: string, batchId: string, itemId: string, body: IntakeRetry = {}): Promise<IntakeBatch> {
    return request("POST", `${base(caseId)}/${batchId}/items/${itemId}/retry`, body);
  },

  cancelItem(caseId: string, batchId: string, itemId: string): Promise<IntakeBatch> {
    return request("POST", `${base(caseId)}/${batchId}/items/${itemId}/cancel`, {});
  },

  cancel(caseId: string, batchId: string): Promise<IntakeBatch> {
    return request("POST", `${base(caseId)}/${batchId}/cancel`, {});
  },
};
