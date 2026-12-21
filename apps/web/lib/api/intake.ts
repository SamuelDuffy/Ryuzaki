// RP02 intake queue: open a batch (one entry per file, with the browser's SHA-256), send each
// file's bytes, then read the batch back. FF05: a file larger than the batch's `chunk_bytes` is
// sent in chunks from the server's durable offset, each with its own SHA-256, so a cut-off
// upload resumes where it stopped. Nothing here logs or stores file content.
import { ApiError, apiBaseUrl, request } from "./client";
import type { components } from "./schema";

export type IntakeBatch = components["schemas"]["IntakeBatchOut"];
export type IntakeItem = components["schemas"]["IntakeItemOut"];
export type IntakeRetry = Partial<components["schemas"]["IntakeRetryRequest"]>;

const base = (caseId: string) =>
  `/v1/cases/${encodeURIComponent(caseId)}/intake/batches`;

/** Above this the browser does not hash the whole file (it would hold it all in memory): the
 *  server's digest of what it received is the record, and each chunk carries its own. */
export const WHOLE_FILE_HASH_MAX = 64 * 1024 * 1024;
/** A chunk refused as not matching its digest is sent again this many times. */
const CHUNK_RESENDS = 2;

/** SHA-256 of a file, hex, from WebCrypto; null where WebCrypto is unavailable (the server
 *  still hashes what it receives). */
export async function sha256Hex(file: Blob): Promise<string | null> {
  if (typeof window === "undefined" || !window.isSecureContext) return null;
  const digest = await crypto.subtle.digest(
    "SHA-256",
    await file.arrayBuffer(),
  );
  return Array.from(new Uint8Array(digest), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
}

async function put(
  url: string,
  body: Blob,
  headers: Record<string, string> = {},
): Promise<IntakeBatch> {
  let res: Response;
  try {
    res = await fetch(url, {
      method: "PUT",
      body,
      headers: { "Content-Type": "application/octet-stream", ...headers },
      credentials: "include",
    });
  } catch {
    throw new ApiError(
      0,
      "The connection dropped while sending the file. What arrived is kept: Resume sends the rest.",
      "upload_interrupted",
    );
  }
  if (!res.ok) {
    let data: { code?: string; message?: string } | null = null;
    try {
      data = await res.json();
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(
      res.status,
      data?.message ?? `API error ${res.status}`,
      data?.code ?? null,
    );
  }
  return (await res.json()) as IntakeBatch;
}

function idempotencyKey(): string {
  const bytes = new Uint8Array(12);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

const WAITING_FOR_BYTES = new Set(["partial", "pending_upload"]);

/** Where an item's upload resumes: its durable offset while partial, else the start. */
function resumeAt(batch: IntakeBatch, itemId: string): number {
  const item = batch.items.find((i) => i.item_id === itemId);
  return item?.state === "partial" ? item.received_bytes : 0;
}

async function putChunk(
  url: string,
  file: File,
  offset: number,
  chunk: number,
): Promise<IntakeBatch> {
  const piece = file.slice(offset, offset + chunk);
  const digest = await sha256Hex(piece);
  return put(url, piece, {
    "Upload-Offset": String(offset),
    ...(digest ? { "Upload-Chunk-SHA256": digest } : {}),
  });
}

/** The chunks from the durable offset until the file is stored (or the item leaves `partial`).
 *  A chunk refused as corrupt is resent; an offset the server disagrees with is re-read. */
async function sendChunks(
  caseId: string,
  batch: IntakeBatch,
  target: { itemId: string; file: File },
  onBatch: (b: IntakeBatch) => void,
): Promise<IntakeBatch> {
  const { itemId, file } = target;
  const url = `${apiBaseUrl()}${base(caseId)}/${batch.batch_id}/items/${itemId}/content`;
  let last = batch;
  let resends = 0;
  let offset = resumeAt(batch, itemId);
  while (offset < file.size) {
    try {
      last = await putChunk(url, file, offset, batch.chunk_bytes);
      resends = 0;
    } catch (err) {
      const code = err instanceof ApiError ? err.code : null;
      if (code === "chunk_digest_mismatch" && resends < CHUNK_RESENDS) resends += 1;
      else if (code === "upload_offset_mismatch") last = await intakeApi.get(caseId, batch.batch_id);
      else throw err;
      if (!WAITING_FOR_BYTES.has(last.items.find((i) => i.item_id === itemId)?.state ?? "")) return last;
      offset = resumeAt(last, itemId);
      continue;
    }
    onBatch(last);
    if (last.items.find((i) => i.item_id === itemId)?.state !== "partial")
      return last;
    offset = resumeAt(last, itemId);
  }
  return last;
}

export const intakeApi = {
  async open(caseId: string, files: File[]): Promise<IntakeBatch> {
    const items = await Promise.all(
      files.map(async (f) => ({
        client_name: f.name.slice(-255) || "file",
        size: f.size,
        sha256: f.size <= WHOLE_FILE_HASH_MAX ? await sha256Hex(f) : null,
      })),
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
  upload(
    caseId: string,
    batchId: string,
    itemId: string,
    file: Blob,
  ): Promise<IntakeBatch> {
    return put(
      `${apiBaseUrl()}${base(caseId)}/${batchId}/items/${itemId}/content`,
      file,
    );
  },

  /** Send what the server still needs: the whole file in one request when it fits, else
   *  chunks from the durable offset (`received_bytes`). `onBatch` sees each chunk's result. */
  send(
    caseId: string,
    batch: IntakeBatch,
    target: { itemId: string; file: File },
    onBatch: (b: IntakeBatch) => void = () => {},
  ): Promise<IntakeBatch> {
    const { itemId, file } = target;
    if (file.size <= batch.chunk_bytes && resumeAt(batch, itemId) === 0)
      return this.upload(caseId, batch.batch_id, itemId, file);
    return sendChunks(caseId, batch, target, onBatch);
  },

  retry(
    caseId: string,
    batchId: string,
    itemId: string,
    body: IntakeRetry = {},
  ): Promise<IntakeBatch> {
    return request("POST", `${base(caseId)}/${batchId}/items/${itemId}/retry`, {
      idempotency_key: idempotencyKey(),
      ...body,
    });
  },

  cancelItem(
    caseId: string,
    batchId: string,
    itemId: string,
  ): Promise<IntakeBatch> {
    return request(
      "POST",
      `${base(caseId)}/${batchId}/items/${itemId}/cancel`,
      {},
    );
  },

  cancel(caseId: string, batchId: string): Promise<IntakeBatch> {
    return request("POST", `${base(caseId)}/${batchId}/cancel`, {});
  },
};
