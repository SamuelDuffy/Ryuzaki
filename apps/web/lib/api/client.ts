import type {
  AccountSample,
  AlternativesPhrasingRequest,
  AlternativesPhrasingResponse,
  CaseCreateRequest,
  CaseEvent,
  CaseFileOut,
  CaseHistory,
  CaseResponse,
  CrossCompareRequest,
  CrossCompareResponse,
  CaseSummary,
  CaseUpdateRequest,
  ComparisonInput,
  ErrorResponse,
  JobState,
  JobStatus,
  ModelsResponse,
  ParsePreviewResponse,
  PlanApprovalRequest,
  PlanRequest,
  PlanResponse,
  PlanReviewRequest,
  PlanReviewResponse,
  PoolEntry,
  DescribeRequest,
  DescribeResponse,
  FieldMapping,
  FileStructure,
  MappingProposal,
  ProfileRules,
  RemovedSample,
  ReportResponse,
} from "./types";
import { mappingOf, setMapping } from "../fieldMapping";

/** The API routes (apps/api/openapi.json) the compare flow uses. */
export interface ApiClient {
  listModels(): Promise<ModelsResponse>;
  /** Size and register rules of a calibrated profile (404 for the mock). */
  getRules(modelProfile: string): Promise<ProfileRules>;
  /** The profile comparisons use: the first calibrated one, else the mock. */
  defaultProfile(): Promise<string>;
  /** `mapping`: read a CSV / JSON records file with these fields (F7b). Without one, such a
   *  file answers 422 `needs_mapping`; a file registered with `setMapping` sends its own. */
  parsePreview(file: File, mapping?: FieldMapping): Promise<ParsePreviewResponse>;
  /** Field paths, kinds and fill rates of an unrecognised records file; values never return. */
  fileStructure(file: File): Promise<FileStructure>;
  /** The local assistant's proposed mapping (or the labelled heuristic when it is off). Only
   *  the file's structure reaches the model. Never applied by the API. */
  mappingProposal(file: File): Promise<MappingProposal>;
  createComparison(input: ComparisonInput): Promise<JobStatus>;
  getStatus(jobId: string): Promise<JobStatus>;
  getReport(jobId: string): Promise<ReportResponse>;
  deleteComparison(jobId: string): Promise<void>;
  /** Ask the local assistant to PROPOSE an action (never runs it). Sends only the request and
   *  file and account names. 503 `agent_unavailable` when no local assistant is configured. */
  plan(input: PlanRequest): Promise<PlanResponse>;
  /** One sentence about a file from its facts only (counts, dates, format; no names). The API
   *  checks it and returns a template sentence (`source: "template"`) if it fails. 503
   *  `agent_unavailable` when no local assistant is configured. */
  describe(input: DescribeRequest): Promise<DescribeResponse>;
  /** Skeptical review of a chosen pair (A7): warnings only, from structure (names, counts,
   *  dates, cleaning counts, links). Never blocks, never changes a choice or a score. */
  planReview(input: PlanReviewRequest): Promise<PlanReviewResponse>;
  /** Wording for the gate's alternatives (A5): the local assistant may reword (never reorder) the
   *  given lines only; the API checks it and returns the lines unchanged if anything fails. */
  alternativesPhrasing(input: AlternativesPhrasingRequest): Promise<AlternativesPhrasingResponse>;
  /** Saved cases on this machine (files, choices, notes; deleted at `delete_after`). */
  listCases(): Promise<CaseSummary[]>;
  createCase(input: CaseCreateRequest): Promise<CaseResponse>;
  getCase(caseId: string): Promise<CaseResponse>;
  /** Only the fields given change; `known`/`questioned: null` clear that side. */
  updateCase(caseId: string, changes: CaseUpdateRequest): Promise<CaseResponse>;
  deleteCase(caseId: string): Promise<void>;
  /** Every pair through the full comparison pipeline; `plan_only` counts without running. */
  crossCompare(caseId: string, input: CrossCompareRequest): Promise<CrossCompareResponse>;
  /** Stores the file's bytes in the case under `fileId` (an exhibit label like "E7"). */
  addCaseFile(caseId: string, file: File, fileId?: string): Promise<CaseFileOut>;
  /** The stored bytes as a File (same name), ready to send to a comparison. */
  getCaseFileContent(
    caseId: string,
    file: Pick<CaseFileOut, "file_id" | "filename"> & Partial<Pick<CaseFileOut, "preview" | "mapping_source">>,
  ): Promise<File>;
  deleteCaseFile(caseId: string, fileId: string): Promise<void>;
  /** Replace a file's tags (F10): the examiner's own labels, never used in scoring. Returns
   *  the file with its tags as stored (trimmed, repeats dropped). */
  setCaseFileTags(caseId: string, fileId: string, tags: string[]): Promise<CaseFileOut>;
  /** The case's audit events, oldest first (never names, notes or text). */
  getCaseHistory(caseId: string): Promise<CaseHistory>;
  /** Record that the examiner approved the assistant's proposal (names are stored hashed). */
  approvePlan(caseId: string, approval: PlanApprovalRequest): Promise<CaseEvent>;
  /** A few of one account's messages (first and last `n`, at most 10 each) so the examiner can
   *  check the account. The text is for display only: never store or log it. */
  accountSample(file: File, speaker: string, n?: number, record?: ViewRecord): Promise<AccountSample>;
  /** What cleaning left out of the file: a count per reason and up to `n` (at most 5) examples
   *  of the removed text. The text is for display only: never store or log it. */
  removedSample(file: File, opts?: RemovedSampleOptions, record?: ViewRecord): Promise<RemovedSample>;
}

/** `n` examples per reason (default 3); `speaker`: one account only; `spread`: examples spread
 *  evenly across the file instead of the first `n`. */
export type RemovedSampleOptions = { n?: number; speaker?: string; spread?: boolean };

/** A file of a saved case: viewing its text is then recorded in the case history (which file,
 *  hashed account, how many shown; never the text). Without it nothing is recorded. */
export type ViewRecord = { caseId: string; fileId: string };

/** An `ErrorResponse` from the API (or a network failure, status 0). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly code: string | null = null,
    readonly requestId: string | null = null,
  ) {
    super(message);
  }
}

/** User-facing text for any error: the API's message plus its request ID for support. */
export function errorText(e: unknown, fallback: string): string {
  if (!(e instanceof ApiError)) return fallback;
  return e.requestId ? `${e.message} (request ID: ${e.requestId})` : e.message;
}

/** Terminal job states (outline 12.5). */
export const TERMINAL_STATES = new Set<JobState>([
  "COMPLETED",
  "INCONCLUSIVE",
  "FAILED_PERMANENT",
  "FAILED_RETRY_EXHAUSTED",
  "CANCELLED",
  "EXPIRED",
]);

export const REPORT_STATES = new Set<JobState>(["COMPLETED", "INCONCLUSIVE"]);

export function apiBaseUrl(): string {
  return process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";
}

function isErrorResponse(x: unknown): x is ErrorResponse {
  return (
    typeof x === "object" &&
    x !== null &&
    typeof (x as ErrorResponse).message === "string" &&
    typeof (x as ErrorResponse).code === "string"
  );
}

export class HttpApiClient implements ApiClient {
  constructor(private readonly baseUrl: string = apiBaseUrl()) {}

  private async request<T>(method: string, path: string, body?: FormData | object, raw = false): Promise<T> {
    let res: Response;
    const json = body !== undefined && !(body instanceof FormData);
    try {
      // The session is an HttpOnly cookie (textstyle_session), so every call sends credentials.
      res = await fetch(`${this.baseUrl}${path}`, {
        method,
        body: json ? JSON.stringify(body) : (body as FormData | undefined),
        headers: json ? { "Content-Type": "application/json" } : undefined,
        credentials: "include",
      });
    } catch {
      throw new ApiError(0, `Could not reach the API at ${this.baseUrl}.`);
    }
    if (!res.ok) {
      // Error bodies are server-controlled ErrorResponse objects that never echo request content.
      let data: unknown = null;
      try {
        data = await res.json();
      } catch {
        /* non-JSON error body */
      }
      const headerId = res.headers.get("X-Request-ID");
      if (isErrorResponse(data)) {
        throw new ApiError(res.status, data.message, data.code, data.request_id ?? headerId);
      }
      throw new ApiError(res.status, `API error ${res.status} ${res.statusText}`.trim(), null, headerId);
    }
    if (res.status === 204) return undefined as T;
    if (raw) return (await res.blob()) as T;
    return (await res.json()) as T;
  }

  private profile: Promise<string> | undefined;

  listModels(): Promise<ModelsResponse> {
    return this.request("GET", "/v1/models");
  }

  getRules(modelProfile: string): Promise<ProfileRules> {
    return this.request("GET", `/v1/models/${encodeURIComponent(modelProfile)}/rules`);
  }

  /** Calibrated profile if the API has one loaded, otherwise "mock" (cached per page load). */
  defaultProfile(): Promise<string> {
    this.profile ??= this.listModels().then(
      (r) => r.models.find((m) => !m.is_mock)?.model_profile ?? "mock",
      (e: unknown) => {
        this.profile = undefined; // retry next time
        throw e;
      },
    );
    return this.profile;
  }

  parsePreview(file: File, mapping?: FieldMapping): Promise<ParsePreviewResponse> {
    const form = new FormData();
    form.append("file", file);
    const m = mapping ?? mappingOf(file)?.mapping;
    if (m) form.append("mapping", JSON.stringify(m));
    return this.request("POST", "/v1/parse-preview", form);
  }

  fileStructure(file: File): Promise<FileStructure> {
    const form = new FormData();
    form.append("file", file);
    return this.request("POST", "/v1/file-structure", form);
  }

  mappingProposal(file: File): Promise<MappingProposal> {
    const form = new FormData();
    form.append("file", file);
    return this.request("POST", "/v1/mapping-proposal", form);
  }

  /** Synchronous on the API: answers 201 with the finished job's status. */
  async createComparison(input: ComparisonInput): Promise<JobStatus> {
    const form = new FormData();
    form.append("model_profile", input.model_profile ?? (await this.defaultProfile()));
    form.append("file_a", input.file_a);
    form.append("file_b", input.file_b);
    form.append("speaker_a", input.speaker_a);
    form.append("speaker_b", input.speaker_b);
    if (input.writing_register) form.append("writing_register", input.writing_register);
    if (input.case_reference) form.append("case_reference", input.case_reference);
    if (input.examiner) form.append("examiner", input.examiner);
    if (input.case_id) form.append("case_id", input.case_id);
    if (input.known_file_id) form.append("known_file_id", input.known_file_id);
    if (input.questioned_file_id) form.append("questioned_file_id", input.questioned_file_id);
    const ma = mappingOf(input.file_a);
    const mb = mappingOf(input.file_b);
    if (ma) {
      form.append("mapping_a", JSON.stringify(ma.mapping));
      form.append("mapping_source_a", ma.source);
    }
    if (mb) {
      form.append("mapping_b", JSON.stringify(mb.mapping));
      form.append("mapping_source_b", mb.source);
    }
    if (input.review_warning_ids) {
      form.append("review_warning_ids", JSON.stringify(input.review_warning_ids));
      if (input.review_phrasing) form.append("review_phrasing", input.review_phrasing);
    }
    // F6b: each distinct file once in pool_files; the entries point at it by index.
    const poolFiles: File[] = [];
    const entries = (side: PoolEntry[] | undefined) =>
      (side ?? []).map((e) => {
        if (!poolFiles.includes(e.file)) poolFiles.push(e.file);
        return {
          file: poolFiles.indexOf(e.file),
          speaker: e.speaker,
          ...(e.file_id ? { file_id: e.file_id } : {}),
          ...(e.link_basis ? { link_basis: e.link_basis } : {}),
        };
      });
    const poolA = entries(input.pool_a);
    const poolB = entries(input.pool_b);
    for (const f of poolFiles) form.append("pool_files", f);
    if (poolA.length) form.append("pool_a", JSON.stringify(poolA));
    if (poolB.length) form.append("pool_b", JSON.stringify(poolB));
    return this.request("POST", "/v1/comparisons", form);
  }

  getStatus(jobId: string): Promise<JobStatus> {
    return this.request("GET", `/v1/comparisons/${encodeURIComponent(jobId)}`);
  }

  getReport(jobId: string): Promise<ReportResponse> {
    return this.request("GET", `/v1/comparisons/${encodeURIComponent(jobId)}/report`);
  }

  deleteComparison(jobId: string): Promise<void> {
    return this.request("DELETE", `/v1/comparisons/${encodeURIComponent(jobId)}`);
  }

  plan(input: PlanRequest): Promise<PlanResponse> {
    return this.request("POST", "/v1/plan", {
      request: input.request,
      files: input.files,
      ...(input.case_id ? { case_id: input.case_id } : {}),
    });
  }

  describe(input: DescribeRequest): Promise<DescribeResponse> {
    return this.request("POST", "/v1/describe", { facts: input.facts });
  }

  planReview(input: PlanReviewRequest): Promise<PlanReviewResponse> {
    return this.request("POST", "/v1/plan-review", input);
  }

  alternativesPhrasing(input: AlternativesPhrasingRequest): Promise<AlternativesPhrasingResponse> {
    return this.request("POST", "/v1/alternatives-phrasing", input);
  }

  async listCases(): Promise<CaseSummary[]> {
    return (await this.request<{ cases: CaseSummary[] }>("GET", "/v1/cases")).cases;
  }

  createCase(input: CaseCreateRequest): Promise<CaseResponse> {
    return this.request("POST", "/v1/cases", input);
  }

  getCase(caseId: string): Promise<CaseResponse> {
    return this.request("GET", `/v1/cases/${encodeURIComponent(caseId)}`);
  }

  updateCase(caseId: string, changes: CaseUpdateRequest): Promise<CaseResponse> {
    return this.request("PATCH", `/v1/cases/${encodeURIComponent(caseId)}`, changes);
  }

  deleteCase(caseId: string): Promise<void> {
    return this.request("DELETE", `/v1/cases/${encodeURIComponent(caseId)}`);
  }

  crossCompare(caseId: string, input: CrossCompareRequest): Promise<CrossCompareResponse> {
    return this.request("POST", `/v1/cases/${encodeURIComponent(caseId)}/cross-compare`, input);
  }

  addCaseFile(caseId: string, file: File, fileId?: string): Promise<CaseFileOut> {
    const form = new FormData();
    form.append("file", file);
    if (fileId) form.append("file_id", fileId);
    const m = mappingOf(file);
    if (m) {
      form.append("mapping", JSON.stringify(m.mapping));
      form.append("mapping_source", m.source);
      // The suggestion shown before approval is recorded too (field paths and codes only).
      if (m.proposal) form.append("mapping_proposal", JSON.stringify(m.proposal));
    }
    return this.request("POST", `/v1/cases/${encodeURIComponent(caseId)}/files`, form);
  }

  async getCaseFileContent(
    caseId: string,
    file: Pick<CaseFileOut, "file_id" | "filename"> & Partial<Pick<CaseFileOut, "preview" | "mapping_source">>,
  ): Promise<File> {
    const blob = await this.request<Blob>(
      "GET",
      `/v1/cases/${encodeURIComponent(caseId)}/files/${encodeURIComponent(file.file_id)}/content`,
      undefined,
      true,
    );
    const out = new File([blob], file.filename, { type: "application/octet-stream" });
    // A mapped file is read with its saved mapping from now on (compare, preview, re-saving).
    if (file.preview?.mapping) setMapping(out, file.preview.mapping, file.mapping_source ?? "examiner");
    return out;
  }

  deleteCaseFile(caseId: string, fileId: string): Promise<void> {
    return this.request("DELETE", `/v1/cases/${encodeURIComponent(caseId)}/files/${encodeURIComponent(fileId)}`);
  }

  setCaseFileTags(caseId: string, fileId: string, tags: string[]): Promise<CaseFileOut> {
    return this.request(
      "PUT",
      `/v1/cases/${encodeURIComponent(caseId)}/files/${encodeURIComponent(fileId)}/tags`,
      { tags },
    );
  }

  getCaseHistory(caseId: string): Promise<CaseHistory> {
    return this.request("GET", `/v1/cases/${encodeURIComponent(caseId)}/history`);
  }

  approvePlan(caseId: string, approval: PlanApprovalRequest): Promise<CaseEvent> {
    return this.request("POST", `/v1/cases/${encodeURIComponent(caseId)}/plan-approvals`, approval);
  }

  accountSample(file: File, speaker: string, n = 5, record?: ViewRecord): Promise<AccountSample> {
    const form = new FormData();
    form.append("file", file);
    form.append("speaker", speaker);
    form.append("n", String(n));
    appendRecord(form, record);
    const m = mappingOf(file)?.mapping;
    if (m) form.append("mapping", JSON.stringify(m));
    return this.request("POST", "/v1/account-sample", form);
  }

  removedSample(file: File, opts: RemovedSampleOptions = {}, record?: ViewRecord): Promise<RemovedSample> {
    const form = new FormData();
    form.append("file", file);
    form.append("n", String(opts.n ?? 3));
    if (opts.speaker !== undefined) form.append("speaker", opts.speaker);
    if (opts.spread) form.append("spread", "true");
    appendRecord(form, record);
    const m = mappingOf(file)?.mapping;
    if (m) form.append("mapping", JSON.stringify(m));
    return this.request("POST", "/v1/removed-sample", form);
  }
}

function appendRecord(form: FormData, record: ViewRecord | undefined) {
  if (!record) return;
  form.append("case_id", record.caseId);
  form.append("file_id", record.fileId);
}
