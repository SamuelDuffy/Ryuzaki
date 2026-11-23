// In-browser mock of the API for explicit demo mode (/demo/*) only.
// Accepts only the bundled synthetic examples so no user text enters demo mode.
import { ApiError, type ApiClient } from "../api/client";
import type {
  ComparisonReport,
  ComparisonRequest,
  JobStatus,
  ParsePreviewRequest,
  ParsePreviewResponse,
  QualityReport,
} from "../api/types";
import { TXT_SPEAKER, listSpeakers } from "../parse";
import { DEMO_EXAMPLES, DEMO_MODEL_VERSIONS, demoQuality, demoReport } from "./fixtures";

type Upload = { exampleId: string; texts: string[] };

const uploads = new Map<string, Upload>();
const jobs = new Map<string, { a: QualityReport; b: QualityReport; exampleId: string }>();

function messagesFor(req: ParsePreviewRequest, speaker: string): string[] {
  if (req.format === "txt") return req.content.split(/\r?\n/).filter((l) => l.trim() !== "");
  return (JSON.parse(req.content) as { speaker: string; content: string }[])
    .filter((m) => m.speaker === speaker)
    .map((m) => m.content);
}

function status(jobId: string, exampleId: string): JobStatus {
  return {
    job_id: jobId,
    status: "COMPLETED",
    stages_completed: ["VALIDATED", "PREPROCESSED", "ENCODED", "SCORED", "REPORTED"],
    model_version: `${DEMO_MODEL_VERSIONS.scorer}:${exampleId}`,
    created_at: new Date(0).toISOString(),
    expires_at: new Date(0).toISOString(),
    warnings: ["DEMO FIXTURE: no model was run."],
  };
}

export class DemoApiClient implements ApiClient {
  async parsePreview(req: ParsePreviewRequest): Promise<ParsePreviewResponse> {
    const example = DEMO_EXAMPLES.find(
      (e) =>
        (e.content_a === req.content && e.format_a === req.format) ||
        (e.content_b === req.content && e.format_b === req.format),
    );
    if (!example) throw new ApiError(422, "Demo mode only accepts the bundled synthetic examples.");
    const parsed = listSpeakers(req.format, req.content);
    if (!parsed.ok) throw new ApiError(422, parsed.error);
    const speaker = req.selected_speaker ?? (req.format === "txt" ? TXT_SPEAKER : null);
    if (speaker !== null && !parsed.speakers.some((s) => s.speaker === speaker)) {
      throw new ApiError(422, "Selected speaker is not present in this input.");
    }
    const upload_id = `demo-upload-${uploads.size + 1}`;
    let quality: QualityReport | null = null;
    if (speaker !== null) {
      const texts = messagesFor(req, speaker);
      uploads.set(upload_id, { exampleId: example.example_id, texts });
      quality = demoQuality(example.example_id, texts);
    }
    return { upload_id, speakers: parsed.speakers, selected_speaker: speaker, quality };
  }

  async createComparison(req: ComparisonRequest): Promise<JobStatus> {
    const a = uploads.get(req.dataset_a.upload_id);
    const b = uploads.get(req.dataset_b.upload_id);
    if (!a || !b) throw new ApiError(404, "Upload not found.");
    const jobId = `demo-${a.exampleId}-${jobs.size + 1}`;
    jobs.set(jobId, {
      exampleId: a.exampleId,
      a: demoQuality(a.exampleId, a.texts),
      b: demoQuality(b.exampleId, b.texts),
    });
    return status(jobId, a.exampleId);
  }

  private job(jobId: string) {
    const job = jobs.get(jobId);
    if (!job) {
      throw new ApiError(404, "Demo report not found. Demo jobs live only in this browser tab; start again.");
    }
    return job;
  }

  async getStatus(jobId: string): Promise<JobStatus> {
    return status(jobId, this.job(jobId).exampleId);
  }

  async getReport(jobId: string): Promise<ComparisonReport> {
    const job = this.job(jobId);
    return demoReport(job.exampleId, job.a, job.b);
  }

  async deleteComparison(jobId: string): Promise<void> {
    this.job(jobId);
    jobs.delete(jobId);
  }
}
