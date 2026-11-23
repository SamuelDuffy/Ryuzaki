import type {
  ComparisonReport,
  ComparisonRequest,
  JobStatus,
  ParsePreviewRequest,
  ParsePreviewResponse,
} from "./types";

/** The subset of API routes (outline 12.1) the compare flow uses. */
export interface ApiClient {
  parsePreview(req: ParsePreviewRequest): Promise<ParsePreviewResponse>;
  createComparison(req: ComparisonRequest): Promise<JobStatus>;
  getStatus(jobId: string): Promise<JobStatus>;
  getReport(jobId: string): Promise<ComparisonReport>;
  deleteComparison(jobId: string): Promise<void>;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Terminal job states (outline 12.5). */
export const TERMINAL_STATES = new Set<JobStatus["status"]>([
  "COMPLETED",
  "INCONCLUSIVE",
  "FAILED_PERMANENT",
  "FAILED_RETRY_EXHAUSTED",
  "CANCELLED",
  "EXPIRED",
]);

export const REPORT_STATES = new Set<JobStatus["status"]>(["COMPLETED", "INCONCLUSIVE"]);

export function apiBaseUrl(): string {
  return process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
}

export class HttpApiClient implements ApiClient {
  constructor(private readonly baseUrl: string = apiBaseUrl()) {}

  private async request<T>(method: string, path: string, body?: unknown, headers?: HeadersInit): Promise<T> {
    let res: Response;
    try {
      res = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers: body === undefined ? headers : { "Content-Type": "application/json", ...headers },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, `Could not reach the API at ${this.baseUrl}.`);
    }
    if (!res.ok) {
      // Error bodies are server-controlled; show only the `detail` string, never request content.
      let detail = res.statusText;
      try {
        const data = (await res.json()) as { detail?: unknown };
        if (typeof data.detail === "string") detail = data.detail;
      } catch {
        /* non-JSON error body */
      }
      throw new ApiError(res.status, `API error ${res.status}: ${detail}`);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  }

  parsePreview(req: ParsePreviewRequest): Promise<ParsePreviewResponse> {
    return this.request("POST", "/v1/parse-preview", req);
  }

  createComparison(req: ComparisonRequest): Promise<JobStatus> {
    return this.request("POST", "/v1/comparisons", req, { "Idempotency-Key": req.client_request_id });
  }

  getStatus(jobId: string): Promise<JobStatus> {
    return this.request("GET", `/v1/comparisons/${encodeURIComponent(jobId)}`);
  }

  getReport(jobId: string): Promise<ComparisonReport> {
    return this.request("GET", `/v1/comparisons/${encodeURIComponent(jobId)}/report`);
  }

  deleteComparison(jobId: string): Promise<void> {
    return this.request("DELETE", `/v1/comparisons/${encodeURIComponent(jobId)}`);
  }
}
