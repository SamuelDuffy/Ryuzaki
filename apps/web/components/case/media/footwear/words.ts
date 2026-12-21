// BT06: the words for the footwear review's codes (one place for the tool and its tables).
import type { CaptureMethod, ImpressionMethod } from "@/lib/api/footwear";

export const METHODS: [ImpressionMethod, string][] = [
  ["scene_impression", "Impression at the scene"],
  ["lift_gel", "Gel lift"],
  ["lift_electrostatic", "Electrostatic lift"],
  ["lift_adhesive", "Adhesive lift"],
  ["cast", "Cast"],
  ["test_impression", "Test impression"],
  ["outsole_photograph", "Photograph of the outsole"],
  ["other", "Other"],
];
export const CAPTURES: [CaptureMethod, string][] = [
  ["photograph_perpendicular", "Photograph, perpendicular"],
  ["photograph_oblique", "Photograph, oblique"],
  ["flatbed_scan", "Flatbed scan"],
  ["screen_capture", "Screen capture"],
  ["unknown", "Not known"],
];
export const label = <T extends string>(list: [T, string][], v: T) => list.find(([k]) => k === v)?.[1] ?? v;

export const STATE: Record<string, string> = {
  within_screening_limits: "Within the screening limits",
  low_quality: "Low quality",
  insufficient_coverage: "Insufficient coverage",
  not_assessed: "Not assessed",
};
export const FLAG: Record<string, string> = {
  coverage_not_marked: "Outsole coverage not marked",
  insufficient_coverage: "Visible outsole below the coverage limit",
  low_contrast: "Contrast below the limit",
  blurred: "Blur measure below the limit",
  scale_absent: "No scale in the image: no physical dimensions",
  scale_not_marked: "Scale present but not marked: resolution not known",
  measures_unavailable: "Pixel measures unavailable",
};
export const MEASURES_REASON: Record<string, string> = {
  format_unsupported: "only PNG images are measured (no decoder for this format)",
  decode_failed: "the image could not be decoded",
  source_unavailable: "the exhibit can't be read now",
  region_too_small: "the marked region is too small",
};
export const ALIGN_REASON: Record<string, string> = {
  too_few_pairs: "too few point pairs for this model (2 for similarity, 3 for affine)",
  coincident_points: "the points on one image coincide",
  collinear_points: "the points lie close to a line",
  reflection: "the fit mirrors the reference (a lift is a mirror image: check the lineage)",
};
export const REASON: Record<string, string> = {
  no_images_declared: "No image is declared yet.",
  no_questioned_declared: "No questioned impression is declared.",
  no_reference_declared: "No reference is declared.",
  gallery_note_not_declared: "The gallery-completeness note is not declared.",
  stale_declarations: "Some declarations name an exhibit that changed or left the case.",
};
