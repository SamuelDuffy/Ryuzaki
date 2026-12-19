import type {
  CaseClocksResponse,
  CaseClockFitResponse,
  CaseDeclaredClocksResponse,
  ClockDeclarationBody,
  ClockDeclarationList,
  ClockDeclarationSaved,
  ClockFitRequest,
  ClockReconcileRequest,
  DeviceLogDeclaration,
  DeviceLogOut,
  DeviceRecordsPage,
  AccountMessages,
  AccountSample,
  AlternativesPhrasingRequest,
  AlternativesPhrasingResponse,
  CaseCreateRequest,
  CaseEvent,
  CaseEventWindowsResponse,
  CaseHeatmapResponse,
  CaseCommunicationsResponse,
  CaseStyleChangeResponse,
  CaseTimelineResponse,
  CaseTurnLatencyResponse,
  CommunicationAccountsPage,
  CommunicationEdgeRecordsPage,
  CommunicationEdgesPage,
  TimelineRecordsPage,
  TimelineSelection,
  CaseReuseResponse,
  CaseWritingFeaturesResponse,
  WritingSensitivity,
  WritingFeatureRecordsPage,
  CaseExportRequest,
  CaseFileOut,
  CaseHistory,
  CaseResponse,
  CrossCompareRequest,
  CrossCompareResponse,
  CaseSummary,
  CaseUpdateRequest,
  ComparisonInput,
  ComparisonSpecCreateRequest,
  ComparisonSpecResponse,
  ErrorResponse,
  EvidenceEventsPage,
  EvidenceMessageView,
  EvidenceQuality,
  JobState,
  MessageRef,
  JobStatus,
  ModelsResponse,
  ParsePreviewResponse,
  PlanApprovalRequest,
  PlanRequest,
  PlanResponse,
  PlanReviewRequest,
  PlanReviewResponse,
  PairInput,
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
import type { components } from "./schema";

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

/** The case's retention policy warns before this export or share: it goes ahead only when sent
 *  again acknowledged (`retention_ack=true`, recorded). A refusal is not this. */
export const retentionWarns = (e: unknown) => e instanceof ApiError && e.code === "retention_ack_required";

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

const BASE = apiBaseUrl();

export async function request<T>(method: string, path: string, body?: FormData | object, raw = false): Promise<T> {
  let res: Response;
  const json = body !== undefined && !(body instanceof FormData);
  try {
    // The session is an HttpOnly cookie (ryuzaki_session), so every call sends credentials.
    res = await fetch(`${BASE}${path}`, {
      method,
      body: json ? JSON.stringify(body) : (body as FormData | undefined),
      headers: json ? { "Content-Type": "application/json" } : undefined,
      credentials: "include",
    });
  } catch {
    throw new ApiError(0, `Could not reach the API at ${BASE}.`);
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
      throw new ApiError(res.status, data.message, data.code, data.request_id || headerId);
    }
    throw new ApiError(res.status, `API error ${res.status} ${res.statusText}`.trim(), null, headerId);
  }
  if (res.status === 204) return undefined as T;
  if (raw) return (await res.blob()) as T;
  return (await res.json()) as T;
}

let profile: Promise<string> | undefined;

/** The pair's files, accounts, field mappings and pooled accounts as multipart fields (the
 *  same for POST /v1/comparisons and POST /v1/evidence-checks). */
function pairForm(input: PairInput): FormData {
  const form = new FormData();
  form.append("file_a", input.file_a);
  form.append("file_b", input.file_b);
  form.append("speaker_a", input.speaker_a);
  form.append("speaker_b", input.speaker_b);
  const ma = mappingOf(input.file_a);
  const mb = mappingOf(input.file_b);
  if (ma) form.append("mapping_a", JSON.stringify(ma.mapping));
  if (mb) form.append("mapping_b", JSON.stringify(mb.mapping));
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
  return form;
}

/** Filters of GET /v1/cases/{id}/evidence/events (`start`/`end`: UTC ISO with an offset). */
export type EvidenceQuery = {
  fileIds?: string[];
  accountRefs?: string[];
  start?: string;
  end?: string;
  undated?: "include" | "exclude" | "only";
  limit?: number;
  cursor?: string;
  snapshotId?: string;
};

/** The shared case scope as the module routes take it (timeline, activity, communications). */
export type ModuleQuery = {
  fileIds?: string[];
  accountRefs?: string[];
  start?: string;
  end?: string;
  tz?: string;
  includeAssumed?: boolean;
  snapshotId?: string;
  /** Declared export coverage, `E1/<start>/<end>` (heatmap, event and latency routes only). */
  coverage?: string[];
};
export type CommsQuery = Omit<ModuleQuery, "accountRefs" | "tz" | "coverage"> & {
  focus: string;
  edgeTypes?: string[];
};

type QueryValue = string | number | boolean | string[] | undefined | null;

/** GET /v1/cases/{id}/{path} with the scope fields and route-specific ones (refs, ids, bounds and
 *  numbers only; never a label or text). */
function get<T>(caseId: string, path: string, q: ModuleQuery, extra: Record<string, QueryValue>): Promise<T> {
  const p = new URLSearchParams();
  for (const f of q.fileIds ?? []) p.append("file_id", f);
  for (const a of q.accountRefs ?? []) p.append("account_ref", a);
  if (q.start) p.set("start", q.start);
  if (q.end) p.set("end", q.end);
  for (const [k, v] of Object.entries(extra)) {
    if (v === undefined || v === null || v === "") continue;
    if (Array.isArray(v)) for (const x of v) p.append(k, x);
    else p.set(k, String(v));
  }
  if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
  const qs = p.toString();
  return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/${path}${qs ? `?${qs}` : ""}`);
}

/** The API routes (apps/api/openapi.json) the app uses. */
export const api = {
  listModels(): Promise<ModelsResponse> {
    return request("GET", "/v1/models");
  },

  getRules(modelProfile: string): Promise<ProfileRules> {
    return request("GET", `/v1/models/${encodeURIComponent(modelProfile)}/rules`);
  },

  /** Calibrated profile if the API has one loaded, otherwise "mock" (cached per page load). */
  defaultProfile(): Promise<string> {
    profile ??= api.listModels().then(
      (r) => r.models.find((m) => !m.is_mock)?.model_profile ?? "mock",
      (e: unknown) => {
        profile = undefined; // retry next time
        throw e;
      },
    );
    return profile;
  },

  parsePreview(file: File, mapping?: FieldMapping): Promise<ParsePreviewResponse> {
    const form = new FormData();
    form.append("file", file);
    const m = mapping ?? mappingOf(file)?.mapping;
    if (m) form.append("mapping", JSON.stringify(m));
    return request("POST", "/v1/parse-preview", form);
  },

  fileStructure(file: File): Promise<FileStructure> {
    const form = new FormData();
    form.append("file", file);
    return request("POST", "/v1/file-structure", form);
  },

  mappingProposal(file: File): Promise<MappingProposal> {
    const form = new FormData();
    form.append("file", file);
    return request("POST", "/v1/mapping-proposal", form);
  },

  /** Synchronous on the API: answers 201 with the finished job's status. */
  async createComparison(input: ComparisonInput): Promise<JobStatus> {
    const form = pairForm(input);
    form.append("model_profile", input.model_profile ?? (await api.defaultProfile()));
    if (input.writing_register) form.append("writing_register", input.writing_register);
    if (input.case_reference) form.append("case_reference", input.case_reference);
    if (input.examiner) form.append("examiner", input.examiner);
    if (input.case_id) form.append("case_id", input.case_id);
    if (input.known_file_id) form.append("known_file_id", input.known_file_id);
    if (input.questioned_file_id) form.append("questioned_file_id", input.questioned_file_id);
    const ma = mappingOf(input.file_a);
    const mb = mappingOf(input.file_b);
    if (ma) form.append("mapping_source_a", ma.source);
    if (mb) form.append("mapping_source_b", mb.source);
    if (input.review_warning_ids) {
      form.append("review_warning_ids", JSON.stringify(input.review_warning_ids));
      if (input.review_phrasing) form.append("review_phrasing", input.review_phrasing);
    }
    if (input.evidence_review) form.append("evidence_review", JSON.stringify(input.evidence_review));
    return request("POST", "/v1/comparisons", form);
  },

  /** T07: the evidence-quality checks of a pair before Compare (nothing is scored). */
  evidenceChecks(input: PairInput): Promise<EvidenceQuality> {
    return request("POST", "/v1/evidence-checks", pairForm(input));
  },

  getStatus(jobId: string): Promise<JobStatus> {
    return request("GET", `/v1/comparisons/${encodeURIComponent(jobId)}`);
  },

  getReport(jobId: string): Promise<ReportResponse> {
    return request("GET", `/v1/comparisons/${encodeURIComponent(jobId)}/report`);
  },

  deleteComparison(jobId: string): Promise<void> {
    return request("DELETE", `/v1/comparisons/${encodeURIComponent(jobId)}`);
  },

  plan(input: PlanRequest): Promise<PlanResponse> {
    return request("POST", "/v1/plan", {
      request: input.request,
      files: input.files,
      ...(input.case_id ? { case_id: input.case_id } : {}),
    });
  },

  describe(input: DescribeRequest): Promise<DescribeResponse> {
    return request("POST", "/v1/describe", { facts: input.facts });
  },

  planReview(input: PlanReviewRequest): Promise<PlanReviewResponse> {
    return request("POST", "/v1/plan-review", input);
  },

  alternativesPhrasing(input: AlternativesPhrasingRequest): Promise<AlternativesPhrasingResponse> {
    return request("POST", "/v1/alternatives-phrasing", input);
  },

  async listCases(): Promise<CaseSummary[]> {
    return (await request<{ cases: CaseSummary[] }>("GET", "/v1/cases")).cases;
  },

  createCase(input: CaseCreateRequest): Promise<CaseResponse> {
    return request("POST", "/v1/cases", input);
  },

  getCase(caseId: string): Promise<CaseResponse> {
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}`);
  },

  updateCase(caseId: string, changes: CaseUpdateRequest): Promise<CaseResponse> {
    return request("PATCH", `/v1/cases/${encodeURIComponent(caseId)}`, changes);
  },

  deleteCase(caseId: string): Promise<void> {
    return request("DELETE", `/v1/cases/${encodeURIComponent(caseId)}`);
  },

  crossCompare(caseId: string, input: CrossCompareRequest): Promise<CrossCompareResponse> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/cross-compare`, input);
  },

  /** T02: pin a comparison specification (from a Cross-compare pair, or an edited pair). */
  createSpec(caseId: string, input: ComparisonSpecCreateRequest): Promise<ComparisonSpecResponse> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/specs`, input);
  },

  getSpec(caseId: string, specId: string): Promise<ComparisonSpecResponse> {
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/specs/${encodeURIComponent(specId)}`);
  },

  /** Score a confirmed specification from the case's own files (refused if anything changed). */
  /** T03: confirmGenre names the spec's declared genre after the automatic check challenged it. */
  runSpec(caseId: string, specId: string, confirmedSha256: string, confirmGenre?: string | null): Promise<JobStatus> {
    return request(
      "POST",
      `/v1/cases/${encodeURIComponent(caseId)}/specs/${encodeURIComponent(specId)}/comparisons`,
      confirmGenre
        ? { confirmed_spec_sha256: confirmedSha256, confirm_declared_register: confirmGenre }
        : { confirmed_spec_sha256: confirmedSha256 },
    );
  },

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
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/files`, form);
  },

  async getCaseFileContent(
    caseId: string,
    file: Pick<CaseFileOut, "file_id" | "filename"> & Partial<Pick<CaseFileOut, "preview" | "mapping_source">>,
  ): Promise<File> {
    const blob = await request<Blob>(
      "GET",
      `/v1/cases/${encodeURIComponent(caseId)}/files/${encodeURIComponent(file.file_id)}/content`,
      undefined,
      true,
    );
    const out = new File([blob], file.filename, { type: "application/octet-stream" });
    // A mapped file is read with its saved mapping from now on (compare, preview, re-saving).
    if (file.preview?.mapping) setMapping(out, file.preview.mapping, file.mapping_source ?? "examiner");
    return out;
  },

  setCaseFileTags(caseId: string, fileId: string, tags: string[]): Promise<CaseFileOut> {
    return request(
      "PUT",
      `/v1/cases/${encodeURIComponent(caseId)}/files/${encodeURIComponent(fileId)}/tags`,
      { tags },
    );
  },

  /** Phase 01: one bounded page of the case's evidence events (ids, labels, times; never text).
   *  The query holds exhibit ids, account refs, UTC bounds, a cursor and a snapshot id only. */
  evidenceEvents(caseId: string, q: EvidenceQuery): Promise<EvidenceEventsPage> {
    const p = new URLSearchParams();
    for (const f of q.fileIds ?? []) p.append("file_id", f);
    for (const a of q.accountRefs ?? []) p.append("account_ref", a);
    if (q.start) p.set("start", q.start);
    if (q.end) p.set("end", q.end);
    if (q.undated) p.set("undated", q.undated);
    if (q.limit) p.set("limit", String(q.limit));
    if (q.cursor) p.set("cursor", q.cursor);
    if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
    const qs = p.toString();
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/evidence/events${qs ? `?${qs}` : ""}`);
  },

  /** Phase 02: counts per local bucket in the scope (metadata only). */
  timeline(caseId: string, q: ModuleQuery & { granularity?: string }): Promise<CaseTimelineResponse> {
    return get(caseId, "timeline", q, { tz: q.tz, granularity: q.granularity, include_assumed: q.includeAssumed });
  },

  /** The records behind one timeline selection (a bucket, a heatmap cell, a window, undated). */
  timelineRecords(caseId: string, q: ModuleQuery & { selection: TimelineSelection; limit?: number; cursor?: string }): Promise<TimelineRecordsPage> {
    const s = q.selection;
    return get(caseId, "timeline/records", { ...q, start: s.start_utc ?? undefined, end: s.end_utc ?? undefined }, {
      kind: s.kind,
      include_assumed: s.kind === "dated" ? s.include_assumed : undefined,
      tz: s.local_cell?.timezone,
      local_weekday: s.local_cell?.weekday,
      local_hour: s.local_cell?.hour,
      limit: q.limit,
      cursor: q.cursor,
    });
  },

  heatmap(caseId: string, q: ModuleQuery): Promise<CaseHeatmapResponse> {
    return get(caseId, "timeline/heatmap", q, { tz: q.tz, include_assumed: q.includeAssumed, coverage: q.coverage });
  },

  /** `event`: an instant with an explicit offset; `durationSeconds`: each window's length. */
  eventWindows(caseId: string, q: ModuleQuery & { event: string; durationSeconds: number }): Promise<CaseEventWindowsResponse> {
    return get(caseId, "timeline/event", { ...q, start: undefined, end: undefined }, {
      event: q.event,
      duration_seconds: q.durationSeconds,
      tz: q.tz,
      include_assumed: q.includeAssumed,
      coverage: q.coverage,
    });
  },

  /** BT01 (experimental): the case's device-log records with their source locators. */
  deviceRecords(caseId: string, snapshotId?: string): Promise<DeviceRecordsPage> {
    const p = new URLSearchParams({ limit: "500" });
    if (snapshotId) p.set("snapshot_id", snapshotId);
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/device-records?${p}`);
  },

  /** BT01 (experimental): place records on one reference clock from declared anchors. */
  reconcileClocks(caseId: string, body: ClockReconcileRequest): Promise<CaseClocksResponse> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/clocks/reconcile`, body);
  },

  /** BT01 (experimental): fit clocks under a declared model (offset, or linear drift). */
  fitClocks(caseId: string, body: ClockFitRequest): Promise<CaseClockFitResponse> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/clocks/fit`, body);
  },

  /** BT01 (experimental): add a device-log CSV with the examiner's declared reading. */
  addDeviceLog(caseId: string, file: File, declaration: DeviceLogDeclaration, fileId?: string): Promise<DeviceLogOut> {
    const form = new FormData();
    form.append("file", file);
    form.append("declaration", JSON.stringify(declaration));
    if (fileId) form.append("file_id", fileId);
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/device-logs`, form);
  },

  /** BT01 (experimental): save the next version of a device's clock declaration. */
  saveClockDeclaration(caseId: string, declaration: ClockDeclarationBody, snapshotId?: string): Promise<ClockDeclarationSaved> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/clock-declarations`, { snapshot_id: snapshotId ?? null, declaration });
  },

  clockDeclarations(caseId: string): Promise<ClockDeclarationList> {
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/clock-declarations`);
  },

  /** BT01 (experimental): saved declarations fitted under an explicit policy. */
  declaredClocks(caseId: string, snapshotId?: string): Promise<CaseDeclaredClocksResponse> {
    const p = new URLSearchParams({ policy: "latest_saved" });
    if (snapshotId) p.set("snapshot_id", snapshotId);
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/clocks/declared?${p}`);
  },

  turnLatency(caseId: string, q: ModuleQuery): Promise<CaseTurnLatencyResponse> {
    return get(caseId, "timeline/latency", q, { include_assumed: q.includeAssumed, coverage: q.coverage });
  },

  /** Phase 05: the focus account's observed edges and the capped one-hop view. */
  communications(caseId: string, q: CommsQuery & { graphLimit?: number }): Promise<CaseCommunicationsResponse> {
    return get(caseId, "communications", q, { focus: q.focus, edge_type: q.edgeTypes, graph_limit: q.graphLimit, include_assumed: q.includeAssumed || undefined });
  },

  communicationEdges(caseId: string, q: CommsQuery & { sort?: string; search?: string; limit?: number; cursor?: string }): Promise<CommunicationEdgesPage> {
    return get(caseId, "communications/edges", q, {
      focus: q.focus,
      edge_type: q.edgeTypes,
      include_assumed: q.includeAssumed || undefined,
      sort: q.sort,
      q: q.search || undefined,
      limit: q.limit,
      cursor: q.cursor,
    });
  },

  communicationEdgeRecords(caseId: string, edgeId: string, q: CommsQuery & { limit?: number; cursor?: string }): Promise<CommunicationEdgeRecordsPage> {
    return get(caseId, `communications/edges/${encodeURIComponent(edgeId)}/records`, q, {
      focus: q.focus,
      include_assumed: q.includeAssumed || undefined,
      limit: q.limit,
      cursor: q.cursor,
    });
  },

  communicationAccounts(caseId: string, q: ModuleQuery & { search?: string; limit?: number; cursor?: string }): Promise<CommunicationAccountsPage> {
    return get(caseId, "communications/accounts", q, { q: q.search || undefined, limit: q.limit, cursor: q.cursor });
  },

  /** Phase 04 (experimental, claim off): one account's style-change scan over a pinned range. */
  styleChange(caseId: string, q: { accountRef: string; start: string; referenceEnd: string; end: string; includeAssumed?: boolean; snapshotId?: string }): Promise<CaseStyleChangeResponse> {
    return get(caseId, "style-change", { snapshotId: q.snapshotId }, {
      account_ref: q.accountRef,
      start: q.start,
      reference_end: q.referenceEnd,
      end: q.end,
      include_assumed: q.includeAssumed,
    });
  },

  /** Phase 03 (algorithmic candidate): verified exact, normalized and near-copy reuse in the
   *  scope, as refs and spans only (snippets come through the audited message view). */
  reuse(
    caseId: string,
    q: ModuleQuery & { matchClasses?: string[]; templates?: string; anchor?: { fileId: string; rowIndex: number } },
  ): Promise<CaseReuseResponse> {
    return get(caseId, "reuse", q, {
      match_class: q.matchClasses,
      templates: q.templates,
      anchor_file_id: q.anchor?.fileId,
      anchor_row_index: q.anchor?.rowIndex,
    });
  },

  /** Phase 09 (descriptive only): the scope's writing-feature rows and stability halves. */
  writingFeatures(
    caseId: string,
    q: ModuleQuery & { eligibility?: string; language?: string; sensitivity?: "exclude_verified_reuse" },
  ): Promise<CaseWritingFeaturesResponse & { sensitivity?: WritingSensitivity }> {
    return get(caseId, "writing-features", q, {
      eligibility: q.eligibility,
      language: q.language,
      include_assumed: q.includeAssumed,
      sensitivity: q.sensitivity,
    });
  },

  writingFeatureRecords(
    caseId: string,
    q: ModuleQuery & { feature: string; applicability?: string; eligibility?: string; language?: string; limit?: number; cursor?: string },
  ): Promise<WritingFeatureRecordsPage> {
    return get(caseId, "writing-features/records", q, {
      feature: q.feature,
      applicability: q.applicability,
      eligibility: q.eligibility,
      language: q.language,
      limit: q.limit,
      cursor: q.cursor,
    });
  },

  /** One message's text by its ref. The API records the view in the case history before it
   *  answers. Display only: keep the text in component state; never store, cache or log it. */
  evidenceMessage(caseId: string, ref: MessageRef): Promise<EvidenceMessageView> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/evidence/message-view`, { ref });
  },

  /** Export exactly the selected results. The bytes are the API's canonical JSON (kept as a
   *  blob so the download matches `document_sha256`); the export is in the case history. */
  exportCase(caseId: string, body: CaseExportRequest, retentionAck = false): Promise<Blob> {
    const ack = retentionAck ? "?retention_ack=true" : "";
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/exports${ack}`, body, true);
  },

  getCaseHistory(caseId: string): Promise<CaseHistory> {
    return request("GET", `/v1/cases/${encodeURIComponent(caseId)}/history`);
  },

  approvePlan(caseId: string, approval: PlanApprovalRequest): Promise<CaseEvent> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/plan-approvals`, approval);
  },

  accountSample(file: File, speaker: string, n = 5, record?: ViewRecord): Promise<AccountSample> {
    const form = new FormData();
    form.append("file", file);
    form.append("speaker", speaker);
    form.append("n", String(n));
    appendRecord(form, record);
    const m = mappingOf(file)?.mapping;
    if (m) form.append("mapping", JSON.stringify(m));
    return request("POST", "/v1/account-sample", form);
  },

  /** Messages for the reader a page at a time: one account, or the whole file (`speaker` null).
   *  `query` filters across the view; `startAt` (a message `index`) replaces `offset`. Display
   *  only: never store or log the text. With `record`, the viewing is recorded in the case. */
  accountMessages(
    file: File,
    speaker: string | null,
    page: { offset: number; limit: number; query: string; startAt?: number },
    record?: ViewRecord,
  ): Promise<AccountMessages> {
    const form = new FormData();
    form.append("file", file);
    if (speaker !== null) form.append("speaker", speaker);
    form.append("offset", String(page.offset));
    form.append("limit", String(page.limit));
    if (page.startAt !== undefined) form.append("start_at", String(page.startAt));
    if (page.query.trim()) form.append("query", page.query.trim());
    appendRecord(form, record);
    const m = mappingOf(file)?.mapping;
    if (m) form.append("mapping", JSON.stringify(m));
    return request("POST", "/v1/account-messages", form);
  },

  removedSample(file: File, opts: RemovedSampleOptions = {}, record?: ViewRecord): Promise<RemovedSample> {
    const form = new FormData();
    form.append("file", file);
    form.append("n", String(opts.n ?? 3));
    if (opts.speaker !== undefined) form.append("speaker", opts.speaker);
    if (opts.spread) form.append("spread", "true");
    appendRecord(form, record);
    const m = mappingOf(file)?.mapping;
    if (m) form.append("mapping", JSON.stringify(m));
    return request("POST", "/v1/removed-sample", form);
  },

  /** I3: how much each scored message moves one comparison's likelihood ratio (positions only,
   *  never text). The same inputs as the comparison, unpooled. With `record` (a saved case), the
   *  viewing is recorded for both files. */
  explainMessages(
    pair: { known: File; knownSpeaker: string; questioned: File; questionedSpeaker: string },
    record?: { caseId: string; knownFileId: string; questionedFileId: string },
    writingRegister?: string | null,
  ): Promise<MessageExplanation> {
    return api.defaultProfile().then((profile) => {
      const form = new FormData();
      form.append("model_profile", profile);
      form.append("file_a", pair.known);
      form.append("file_b", pair.questioned);
      form.append("speaker_a", pair.knownSpeaker);
      form.append("speaker_b", pair.questionedSpeaker);
      if (writingRegister) form.append("writing_register", writingRegister);
      const ma = mappingOf(pair.known)?.mapping;
      const mb = mappingOf(pair.questioned)?.mapping;
      if (ma) form.append("mapping_a", JSON.stringify(ma));
      if (mb) form.append("mapping_b", JSON.stringify(mb));
      if (record) {
        form.append("case_id", record.caseId);
        form.append("known_file_id", record.knownFileId);
        form.append("questioned_file_id", record.questionedFileId);
      }
      return request<MessageExplanation>("POST", "/v1/explain/messages", form);
    });
  },
};

export type MessageExplanation = components["schemas"]["MessageExplanation"];

function appendRecord(form: FormData, record: ViewRecord | undefined) {
  if (!record) return;
  form.append("case_id", record.caseId);
  form.append("file_id", record.fileId);
}

/** I4 grammar view (technical email only): LambdaG's token table for one pair, on the POSNoise
 *  skeleton of the questioned account. Display only: never store or log the tokens. With
 *  `record` (the QUESTIONED file of a saved case), the viewing is recorded in the case. */
export type GrammarView = components["schemas"]["GrammarViewResponse"];

export function grammarView(
  pair: { known: File; knownSpeaker: string; questioned: File; questionedSpeaker: string },
  record?: ViewRecord,
): Promise<GrammarView> {
  const form = new FormData();
  form.append("file_a", pair.known);
  form.append("file_b", pair.questioned);
  form.append("speaker_a", pair.knownSpeaker);
  form.append("speaker_b", pair.questionedSpeaker);
  form.append("writing_register", "email_technical");
  const ma = mappingOf(pair.known)?.mapping;
  const mb = mappingOf(pair.questioned)?.mapping;
  if (ma) form.append("mapping_a", JSON.stringify(ma));
  if (mb) form.append("mapping_b", JSON.stringify(mb));
  appendRecord(form, record);
  return request<GrammarView>("POST", "/v1/explain/grammar", form);
}
