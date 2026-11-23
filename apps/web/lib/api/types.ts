// Friendly aliases over the generated OpenAPI types (lib/api/schema.d.ts).
// Regenerate with `npm run gen:api`; never edit schema.d.ts by hand.
// These mirror packages/core/textstyle_core/schemas/reports.py via the API spec.
import type { components, paths } from "./schema";

type Schemas = components["schemas"];

export type Decision = Schemas["Decision"];
export type ScoreSemantics = Schemas["ScoreSemantics"];
export type QualityReport = Schemas["QualityReport"];
export type ComponentScore = Schemas["ComponentScore"];
export type ComparisonReport = Schemas["ComparisonReport"];
export type InputFormat = Schemas["InputFormat"];
export type SpeakerSummary = Schemas["SpeakerSummary"];
export type JobStatus = Schemas["JobStatus"];
export type JobState = Schemas["JobState"];
export type DemoExample = Schemas["DemoExample"];

export type ParsePreviewRequest =
  paths["/v1/parse-preview"]["post"]["requestBody"]["content"]["application/json"];
export type ParsePreviewResponse =
  paths["/v1/parse-preview"]["post"]["responses"]["200"]["content"]["application/json"];
export type ComparisonRequest =
  paths["/v1/comparisons"]["post"]["requestBody"]["content"]["application/json"];
