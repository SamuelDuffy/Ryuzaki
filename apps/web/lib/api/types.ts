// Friendly aliases over the generated OpenAPI types (lib/api/schema.d.ts).
// Regenerate with `npm run gen:api` (reads apps/api/openapi.json); never edit schema.d.ts by hand.
// Report shapes mirror packages/core/textstyle_core/schemas/reports.py via the API spec.
import type { components } from "./schema";

type Schemas = components["schemas"];

export type QualityReport = Schemas["QualityReport"];
export type ComponentScore = Schemas["ComponentScore"];
export type ComparisonReport = Schemas["ComparisonReport"];
export type ReportResponse = Schemas["ReportResponse"];
export type JobStatus = Schemas["JobStatusResponse"];
export type ParsePreviewResponse = Schemas["ParsePreviewResponse"];
export type SpeakerSummary = Schemas["SpeakerSummary"];
export type DemoExample = Schemas["DemoExample"];
export type DemoFile = Schemas["DemoFile"];
export type ErrorResponse = Schemas["ErrorResponse"];

export type Decision = ComparisonReport["decision"];
export type ScoreSemantics = ComponentScore["score_semantics"];
export type JobState = JobStatus["status"];
export type InputFormat = ParsePreviewResponse["format"];

/** Multipart fields of POST /v1/comparisons (files are sent as Blobs with a .txt/.json name). */
export type ComparisonInput = {
  file_a: File;
  file_b: File;
  speaker_a: string;
  speaker_b: string;
};
