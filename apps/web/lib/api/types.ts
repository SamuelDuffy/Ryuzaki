// Friendly aliases over the generated OpenAPI types (lib/api/schema.d.ts).
// Regenerate with `npm run gen:api` (reads apps/api/openapi.json); never edit schema.d.ts by hand.
// Report shapes mirror packages/core/ryuzaki_core/schemas/reports.py via the API spec.
import type { components } from "./schema";

type Schemas = components["schemas"];

export type QualityReport = Schemas["QualityReport"];
export type ComponentScore = Schemas["ComponentScore"];
export type ComparisonReport = Schemas["ComparisonReport"];
export type CaseValidation = Schemas["CaseValidation"];
export type ValidatedRate = Schemas["ValidatedRate"];
export type Eligibility = Schemas["Eligibility"];
export type ConditionEligibility = Schemas["ConditionEligibility"];
export type ErrorRate = Schemas["ErrorRate"];
export type StyleFeatures = Schemas["StyleFeatures"];
export type ReportResponse = Schemas["ReportResponse"];
export type JobStatus = Schemas["JobStatusResponse"];
export type ParsePreviewResponse = Schemas["ParsePreviewResponse"];
export type SpeakerSummary = Schemas["SpeakerSummary"];
/** The deployed register gate's reading of a file or speaker (no text; score is uncalibrated). */
export type RegisterVerdict = Schemas["RegisterVerdict"];
export type ErrorResponse = Schemas["ErrorResponse"];
export type ModelsResponse = Schemas["ModelsResponse"];
export type ProfileRules = Schemas["ProfileRulesResponse"];
export type RegisterRules = Schemas["RegisterRules"];
export type PlanRequest = Schemas["PlanRequest"];
export type PlanResponse = Schemas["PlanResponse"];
/** A7: the skeptical reviewer's request (structure only) and its warnings. */
export type PlanReviewRequest = Schemas["PlanReviewRequest"];
export type PlanReviewResponse = Schemas["PlanReviewResponse"];
export type ReviewWarning = Schemas["ReviewWarning"];
/** A5: the gate's alternatives' lines (no account names) and their checked wording. */
export type AlternativesPhrasingRequest = Schemas["AlternativesPhrasingRequest"];
export type AlternativesPhrasingResponse = Schemas["AlternativesPhrasingResponse"];
export type DescribeRequest = Schemas["DescribeRequest"];
export type DescribeResponse = Schemas["DescribeResponse"];
export type CaseResponse = Schemas["CaseResponse"];
export type CaseSummary = Schemas["CaseSummary"];
export type CaseFileOut = Schemas["CaseFileOut"];
export type CaseChoice = Schemas["CaseChoice"];
/** Cross-comparison inside a case: one account (or all) of a file against every account of another. */
export type CrossCompareRequest = Schemas["CrossCompareRequest"];
export type CrossCompareResponse = Schemas["CrossCompareResponse"];
export type CrossPair = Schemas["CrossPair"];
export type CrossAccount = Schemas["CrossAccount"];
/** T02: an immutable comparison specification kept with a case, and whether it can run now. */
export type ComparisonSpec = Schemas["ComparisonSpec"];
export type ComparisonSpecResponse = Schemas["ComparisonSpecResponse"];
export type ComparisonSpecCreateRequest = Schemas["ComparisonSpecCreateRequest"];
export type SpecSource = Schemas["SpecSource"];
export type SpecProblem = Schemas["SpecProblem"];
/** T07: evidence-quality checks of a pair before scoring (counts and codes, never text). */
export type EvidenceQuality = Schemas["EvidenceQuality"];
export type EvidenceIssue = Schemas["EvidenceIssue"];
/** Sent as JSON in the `evidence_review` form field of POST /v1/comparisons. */
export type EvidenceReviewIn = { checks_sha256: string; reviewed: EvidenceIssue["code"][] };
export type CaseCreateRequest = Schemas["CaseCreateRequest"];
export type CaseUpdateRequest = Schemas["CaseUpdateRequest"];
/** One audit-trail event of a saved case (ids, hashes, counts and times only). */
export type CaseEvent = Schemas["CaseEvent"];
export type CaseHistory = Schemas["CaseHistoryResponse"];
export type PlanApprovalRequest = Schemas["PlanApprovalRequest"];
export type CaseLink = Schemas["CaseLink"];
/** A few of one account's messages (F6): shown on request, never stored or logged. */
export type AccountMessages = Schemas["AccountMessagesResponse"];
export type AccountSample = Schemas["AccountSampleResponse"];
export type SampleMessage = Schemas["SampleMessage"];
/** What cleaning left out of one file (F7a): shown on request, never stored or logged. */
export type RemovedSample = Schemas["RemovedSampleResponse"];
export type RemovedGroup = Schemas["RemovedGroup"];
export type RemovedExample = Schemas["RemovedExample"];
/** F7b/A4: which fields of a CSV / JSON record hold the account, text, time and conversation. */
export type FieldMapping = Schemas["FieldMapping"];
/** Structure of an unrecognised record file: field paths, kinds, fill rates and sample rows
 *  with every value replaced by its shape (never a value from the file). */
export type FileStructure = Schemas["FileStructureResponse"];
export type FieldInfo = Schemas["FieldInfo"];
export type ValueShape = Schemas["ValueShape"];
export type MappingProposal = Schemas["MappingProposalResponse"];
export type MappingSource = NonNullable<CaseFileOut["mapping_source"]>;
/** The suggestion shown before a mapping was approved (recorded with the case file). */
export type MappingProposalShown = Schemas["MappingProposalShown"];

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
  /** Model profile to score with; omitted = the API's first calibrated (non-mock) profile. */
  model_profile?: string;
  /** Examiner-declared genre of both files; omitted = detected automatically. */
  writing_register?: WritingRegister;
  /** Printed on the signable report and recorded in the audit trail. */
  case_reference?: string;
  examiner?: string;
  /** Saved case the comparison runs from: recorded in that case's history. */
  case_id?: string;
  /** Ids of the automatic pre-compare checks shown for this pair ([] = none fired); omitted =
   *  the checks didn't run. Recorded with the comparison. */
  review_warning_ids?: string[];
  review_phrasing?: PlanReviewResponse["phrasing"];
  /** F6b, opt-in: linked accounts to pool into the known (a) or questioned (b) side. The link
   *  is the examiner's assumption; the API refuses an account on both sides (pool_overlap). */
  pool_a?: PoolEntry[];
  pool_b?: PoolEntry[];
  /** With case_id: the case exhibits holding speaker_a / speaker_b, so the case keeps the
   *  comparison (accounts and answer) in its list. */
  known_file_id?: string;
  questioned_file_id?: string;
  /** T07: the evidence checks the examiner reviewed for exactly these files and accounts. */
  evidence_review?: EvidenceReviewIn;
};
/** Phase 01: case evidence events (metadata only, never text) and the audited message view. */
export type EvidenceEventsPage = Schemas["EvidenceEventsPage"];
export type EvidenceEvent = Schemas["EvidenceEvent"];
export type EvidenceSourceStatus = Schemas["EvidenceSourceStatus"];
export type EvidenceMessageView = Schemas["EvidenceMessageView"];
export type MessageRef = Schemas["MessageRef"];
/** Phase 01 step 5: export only the selected results (canonical JSON, never message text). */
export type CaseExportRequest = Schemas["CaseExportRequest"];
export type CaseExportResponse = Schemas["CaseExportResponse"];
/** Case workspace modules (Phase 02 timeline and activity, Phase 05 communications, Phase 04
 *  style change): metadata-only results; text only ever through the audited message view. */
export type CaseSnapshot = Schemas["CaseSnapshot"];
export type CaseTimelineResponse = Schemas["CaseTimelineResponse"];
export type TimelineBucket = Schemas["TimelineBucket"];
export type TimelineSelection = Schemas["TimelineSelection"];
export type TimelineStatusCounts = Schemas["TimelineStatusCounts"];
export type TimelineRecordsPage = Schemas["TimelineRecordsPage"];
export type CaseHeatmapResponse = Schemas["CaseHeatmapResponse"];
export type HeatmapCell = Schemas["HeatmapCell"];
export type CaseEventWindowsResponse = Schemas["CaseEventWindowsResponse"];
export type CaseTurnLatencyResponse = Schemas["CaseTurnLatencyResponse"];
export type ConversationLatency = Schemas["ConversationLatency"];
export type CaseCommunicationsResponse = Schemas["CaseCommunicationsResponse"];
export type CommunicationEdge = Schemas["CommunicationEdge"];
export type CommunicationAccount = Schemas["CommunicationAccount"];
export type CommunicationEdgesPage = Schemas["CommunicationEdgesPage"];
export type CommunicationEdgeRecordsPage = Schemas["CommunicationEdgeRecordsPage"];
export type CommunicationAccountsPage = Schemas["CommunicationAccountsPage"];
export type CaseStyleChangeResponse = Schemas["CaseStyleChangeResponse"];
export type StyleChangePayload = Schemas["StyleChangePayload"];
export type StyleChangeWindow = Schemas["StyleChangeWindow"];
export type CaseReuseResponse = Schemas["CaseReuseResponse"];
export type ReusePair = Schemas["ReusePair"];
export type ReuseGroup = Schemas["ReuseGroup"];
export type ReuseOccurrence = Schemas["ReuseOccurrence"];
export type ReuseFirstObserved = Schemas["ReuseFirstObserved"];
export type CaseWritingFeaturesResponse = Schemas["CaseWritingFeaturesResponse"];
export type CaseWritingFeaturesSensitivityResponse = Schemas["CaseWritingFeaturesSensitivityResponse"];
export type WritingSensitivity = Schemas["WritingSensitivity"];
export type FeatureRow = Schemas["FeatureRow"];
export type WritingFeatureRecordsPage = Schemas["WritingFeatureRecordsPage"];
/** BT01 (experimental): device-log records and clock reconciliation. */
export type DeviceRecordsPage = Schemas["DeviceRecordsPage"];
export type DeviceRecord = Schemas["DeviceRecord"];
export type DeviceRecordRef = Schemas["DeviceRecordRef"];
export type ClockReconcileRequest = Schemas["ClockReconcileRequest"];
export type CaseClocksResponse = Schemas["CaseClocksResponse"];
export type DeviceLogOut = Schemas["DeviceLogOut"];
export type DeviceLogDeclaration = Schemas["DeviceLogDeclaration"];
export type ClockFitRequest = Schemas["ClockFitRequest"];
export type CaseClockFitResponse = Schemas["CaseClockFitResponse"];
export type ClockPlacement = Schemas["ClockPlacement"];
export type DriftEstimate = Schemas["DriftEstimate"];
export type ClockDeclarationBody = Schemas["ClockDeclarationBody"];
export type SavedClockDeclaration = Schemas["SavedClockDeclaration"];
export type ClockDeclarationSaved = Schemas["ClockDeclarationSaved"];
export type ClockDeclarationList = Schemas["ClockDeclarationList"];
export type CaseDeclaredClocksResponse = Schemas["CaseDeclaredClocksResponse"];
/** The files and accounts of one pair: what POST /v1/evidence-checks reads. */
export type PairInput = Pick<ComparisonInput, "file_a" | "file_b" | "speaker_a" | "speaker_b" | "pool_a" | "pool_b">;
export type CaseComparison = Schemas["CaseComparison"];

/** A linked account to pool into a side: the file holding it, the exact account name, its
 *  exhibit and the link's basis code. Sent as `pool_files` + the JSON `pool_a` / `pool_b`. */
export type PoolEntry = {
  file: File;
  speaker: string;
  file_id?: string;
  link_basis?: CaseLink["basis"];
};
/** A pooled account as the report records it (F6b). */
export type PooledAccount = Schemas["PooledAccount"];

export const WRITING_REGISTERS = [
  ["sms", "Text messages (SMS)"],
  ["email", "Email"],
  ["email_technical", "Technical email, e.g. software-project mailing lists (needs 10+ questioned messages)"],
  ["forum", "Forum / social media posts"],
  ["irc", "Group chat (IRC-style)"],
  ["essay", "Essays (not calibrated: always inconclusive)"],
  ["wiki_article", "Encyclopedia articles (not calibrated)"],
  ["wiki_talk", "Wiki talk pages (not calibrated)"],
] as const;
export type WritingRegister = (typeof WRITING_REGISTERS)[number][0];
