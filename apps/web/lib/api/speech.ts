// LE10 speech-to-text and translation of WAV recordings. Transcripts and translations are
// derivatives in the derivative store: pending until the examiner approves them, searchable only
// then, and every segment is a native sample range of the original recording. The status route
// is metadata only; the transcript text comes only from the audited view route.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type SpeechStatus = S["SpeechStatus"];
export type SpeechExhibit = S["SpeechExhibit"];
export type SpeechTranscriptSummary = S["SpeechTranscriptSummary"];
export type SpeechTranslationSummary = S["SpeechTranslationSummary"];
export type TranscriptView = S["TranscriptView"];
export type SegmentView = S["SegmentView"];
export type CoverageGap = S["CoverageGap"];
export type DerivativeRecord = S["DerivativeRecord"];

const base = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}`;

export const speechApi = {
  status(caseId: string, fileId: string): Promise<SpeechStatus> {
    return request("GET", `${base(caseId)}/speech?file_id=${encodeURIComponent(fileId)}`);
  },
  transcribe(caseId: string, fileId: string, language: "es" | "en"): Promise<DerivativeRecord> {
    return request("POST", `${base(caseId)}/exhibits/${encodeURIComponent(fileId)}/transcribe`, { language });
  },
  translate(caseId: string, transcriptId: string): Promise<DerivativeRecord> {
    return request("POST", `${base(caseId)}/speech/${transcriptId}/translate`, { target_language: "en" });
  },
  /** Recorded as viewed (speech_transcript) before it answers. */
  view(caseId: string, transcriptId: string, translationId?: string): Promise<TranscriptView> {
    return request("POST", `${base(caseId)}/speech/${transcriptId}/view`, translationId ? { translation_id: translationId } : {});
  },
  redact(caseId: string, transcriptId: string, start: number, end: number): Promise<SpeechTranscriptSummary> {
    return request("POST", `${base(caseId)}/speech/${transcriptId}/redactions`, { sample_start: start, sample_end: end });
  },
  approve(caseId: string, derivativeId: string): Promise<DerivativeRecord> {
    return request("POST", `${base(caseId)}/artifacts/derivatives/${derivativeId}/approve`);
  },
  revoke(caseId: string, derivativeId: string): Promise<DerivativeRecord> {
    return request("POST", `${base(caseId)}/artifacts/derivatives/${derivativeId}/revoke`);
  },
};

export const LANGUAGE: Record<string, string> = { es: "Spanish", en: "English" };
export const lang = (code: string | null | undefined) => (code ? (LANGUAGE[code] ?? code) : "–");

export const GAP_TEXT: Record<string, string> = {
  recording_unreadable: "Recording unreadable",
  codec_unsupported: "Codec not supported",
  sample_rate_unsupported: "Sample rate not supported",
  channels_unsupported: "Channel count not supported",
  no_frames: "No audio frames",
  language_mismatch: "Wrong language",
  language_undetermined: "Language not determined",
  language_pair_unsupported: "Language pair not supported",
  no_speech: "No speech found",
  segment_out_of_range: "Segments dropped",
};

export const STATUS_TEXT: Record<string, string> = { pending: "Pending your review", approved: "Approved", revoked: "Revoked" };
