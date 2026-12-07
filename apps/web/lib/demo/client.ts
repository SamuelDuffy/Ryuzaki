// In-browser mock of the API for explicit demo mode (/demo/*) only. It speaks the same
// request/response types as the real API (apps/api/openapi.json) but accepts only the
// bundled synthetic example files, so no user text enters demo mode.
import { ApiError, type ApiClient } from "../api/client";
import type {
  AlternativesPhrasingResponse,
  CaseEvent,
  AccountSample,
  CaseFileOut,
  CaseHistory,
  CaseResponse,
  CrossCompareResponse,
  CaseSummary,
  ComparisonInput,
  DemoExample,
  DemoFile,
  JobStatus,
  ModelsResponse,
  ParsePreviewResponse,
  PlanResponse,
  PlanReviewResponse,
  DescribeResponse,
  FileStructure,
  MappingProposal,
  RegisterVerdict,
  ProfileRules,
  QualityReport,
  RemovedSample,
  ReportResponse,
} from "../api/types";
import { DEMO_EXAMPLES, DEMO_MODEL_PROFILE, DEMO_MODEL_VERSION, demoQuality, demoReport, type DemoMessage } from "./fixtures";

const JOB_TTL_MS = 60 * 60 * 1000;

type DemoJob = { exampleId: string; a: QualityReport; b: QualityReport; createdAt: Date };
const jobs = new Map<string, DemoJob>();

/** Finds the bundled fixture file whose content matches the upload exactly. */
async function fixtureFor(file: File, field: string): Promise<{ example: DemoExample; demoFile: DemoFile }> {
  const text = await file.text();
  for (const example of DEMO_EXAMPLES) {
    for (const demoFile of [example.file_a, example.file_b]) {
      if (demoFile.content === text) return { example, demoFile };
    }
  }
  throw new ApiError(422, `${field}: demo mode only accepts the bundled synthetic examples.`, "unusable_content");
}

/** Parses the two chat formats used by the bundled fixtures (they are written to be parseable). */
function parseFixture(f: DemoFile): DemoMessage[] {
  if (f.filename.endsWith(".json")) {
    return (JSON.parse(f.content) as { speaker: string; content: string; timestamp?: string }[]).map((m) => ({
      speaker: m.speaker,
      content: m.content,
      timestamp: m.timestamp ?? null,
    }));
  }
  return f.content.split("\n").map((line) => {
    const m = /^\[([^\]]+)\] ([^:]+): (.*)$/.exec(line);
    if (!m) throw new Error("demo fixture TXT line is malformed");
    return { timestamp: `${m[1].replace(" ", "T")}Z`, speaker: m[2], content: m[3] };
  });
}

function status(jobId: string, job: DemoJob): JobStatus {
  return {
    job_id: jobId,
    status: "INCONCLUSIVE",
    stages_completed: ["VALIDATED", "PREPROCESSED", "REPORTED"],
    model_profile: DEMO_MODEL_PROFILE,
    model_version: DEMO_MODEL_VERSION,
    created_at: job.createdAt.toISOString(),
    expires_at: new Date(job.createdAt.getTime() + JOB_TTL_MS).toISOString(),
    warnings: ["DEMO FIXTURE: no model was run."],
  };
}

export class DemoApiClient implements ApiClient {
  async listModels(): Promise<ModelsResponse> {
    return { models: [] };
  }

  async getRules(): Promise<ProfileRules> {
    throw new ApiError(404, "Demo mode has no calibrated profile.", "not_found");
  }

  async defaultProfile(): Promise<string> {
    return "mock";
  }

  async parsePreview(file: File): Promise<ParsePreviewResponse> {
    const { demoFile } = await fixtureFor(file, "file");
    const messages = parseFixture(demoFile);
    const counts = new Map<string, { n: number; t: number }>();
    for (const m of messages) {
      const c = counts.get(m.speaker) ?? { n: 0, t: 0 };
      c.n += 1;
      c.t += m.content.split(/\s+/).filter(Boolean).length;
      counts.set(m.speaker, c);
    }
    const digest = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
    // Demo mode has no deployed profile, so no register gate: say so, never guess.
    const noGate = (n: number): RegisterVerdict => ({
      status: "unavailable",
      writing_register: null,
      supported: null,
      reason: "no_register_gate",
      gate_score: null,
      gate_score_semantics: null,
      n_messages: n,
      min_messages: 5,
      model_profile: null,
      gate_version: null,
    });
    return {
      format: demoFile.filename.endsWith(".json") ? "json" : "txt",
      parser_version: "demo-fixture-parser-0",
      sha256: [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join(""),
      n_bytes: file.size,
      n_messages: messages.length,
      n_unparsed_lines: 0,
      excluded_reason_counts: {},
      speakers: [...counts]
        .map(([speaker, c]) => ({ speaker, n_messages: c.n, n_tokens: c.t, register_check: noGate(c.n) }))
        .sort((x, y) => y.n_messages - x.n_messages || x.speaker.localeCompare(y.speaker)),
      register_check: noGate(messages.length),
      warnings: ["DEMO FIXTURE: parsed in this browser; nothing was sent to the API."],
    };
  }

  async createComparison(input: ComparisonInput): Promise<JobStatus> {
    const a = await fixtureFor(input.file_a, "file_a");
    const b = await fixtureFor(input.file_b, "file_b");
    const msgsA = parseFixture(a.demoFile);
    const msgsB = parseFixture(b.demoFile);
    if (!msgsA.some((m) => m.speaker === input.speaker_a)) {
      throw new ApiError(422, "speaker_a has no messages in its file.", "speaker_not_found");
    }
    if (!msgsB.some((m) => m.speaker === input.speaker_b)) {
      throw new ApiError(422, "speaker_b has no messages in its file.", "speaker_not_found");
    }
    const exampleId = a.example.example_id;
    const jobId = `demo-${exampleId}-${jobs.size + 1}`;
    const job: DemoJob = {
      exampleId,
      a: demoQuality(exampleId, msgsA, input.speaker_a),
      b: demoQuality(b.example.example_id, msgsB, input.speaker_b),
      createdAt: new Date(),
    };
    jobs.set(jobId, job);
    return status(jobId, job);
  }

  private job(jobId: string): DemoJob {
    const job = jobs.get(jobId);
    if (!job) {
      throw new ApiError(404, "Demo report not found. Demo jobs live only in this browser tab; start again.", "not_found");
    }
    return job;
  }

  async getStatus(jobId: string): Promise<JobStatus> {
    return status(jobId, this.job(jobId));
  }

  async getReport(jobId: string): Promise<ReportResponse> {
    const job = this.job(jobId);
    const s = status(jobId, job);
    return {
      job_id: jobId,
      status: s.status,
      generated_at: s.created_at,
      deletion_deadline: s.expires_at,
      report: demoReport(job.exampleId, job.a, job.b),
    };
  }

  async deleteComparison(jobId: string): Promise<void> {
    this.job(jobId);
    jobs.delete(jobId);
  }

  /** Demo mode has no local assistant: always "off", never a made-up plan. */
  async plan(): Promise<PlanResponse> {
    throw new ApiError(503, "Demo mode has no local assistant.", "agent_unavailable");
  }

  /** Nor a made-up file description. */
  async describe(): Promise<DescribeResponse> {
    throw new ApiError(503, "Demo mode has no local assistant.", "agent_unavailable");
  }

  /** Demo mode has no API to review a pair with: no warnings are made up. */
  async planReview(): Promise<PlanReviewResponse> {
    throw new ApiError(501, "The reviewer isn’t available in demo mode.", "unsupported_in_demo");
  }

  /** Nor an assistant to word the alternatives: the fixed wording stays. */
  async alternativesPhrasing(): Promise<AlternativesPhrasingResponse> {
    throw new ApiError(503, "Demo mode has no local assistant.", "agent_unavailable");
  }

  // Saved cases keep real files on this machine; demo mode never stores anything.
  private noCases(): never {
    throw new ApiError(501, "Saving cases isn’t available in demo mode. Use the live workspace.", "unsupported_in_demo");
  }

  async listCases(): Promise<CaseSummary[]> {
    return this.noCases();
  }

  async createCase(): Promise<CaseResponse> {
    return this.noCases();
  }

  async getCase(): Promise<CaseResponse> {
    return this.noCases();
  }

  async crossCompare(): Promise<CrossCompareResponse> {
    return this.noCases();
  }

  async updateCase(): Promise<CaseResponse> {
    return this.noCases();
  }

  async deleteCase(): Promise<void> {
    return this.noCases();
  }

  async addCaseFile(): Promise<CaseFileOut> {
    return this.noCases();
  }

  async getCaseFileContent(): Promise<File> {
    return this.noCases();
  }

  async deleteCaseFile(): Promise<void> {
    return this.noCases();
  }

  async setCaseFileTags(): Promise<CaseFileOut> {
    return this.noCases();
  }

  async getCaseHistory(): Promise<CaseHistory> {
    return this.noCases();
  }

  async approvePlan(): Promise<CaseEvent> {
    return this.noCases();
  }

  /** Demo mode has only the bundled chat fixtures: nothing needs a field mapping. */
  async fileStructure(): Promise<FileStructure> {
    throw new ApiError(501, "Field mapping isn’t available in demo mode.", "unsupported_in_demo");
  }

  async mappingProposal(): Promise<MappingProposal> {
    throw new ApiError(501, "Field mapping isn’t available in demo mode.", "unsupported_in_demo");
  }

  /** Demo mode never shows message text. */
  async accountSample(): Promise<AccountSample> {
    throw new ApiError(501, "Showing messages isn’t available in demo mode.", "unsupported_in_demo");
  }

  /** Demo mode never shows removed text. */
  async removedSample(): Promise<RemovedSample> {
    throw new ApiError(501, "Showing removed text isn’t available in demo mode.", "unsupported_in_demo");
  }
}
