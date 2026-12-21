// Cross-platform eligibility: display text for platforms, registers, diagnostic and enrollment
// codes (codes come from the service; this only names them).
import { ApiError } from "@/lib/api/client";
import type { Platform, WritingRegister } from "@/lib/api/crossPlatform";
import type { RunStatus } from "../analysis/kit";

export const PLATFORMS: [Platform, string][] = [
  ["whatsapp", "WhatsApp"],
  ["telegram", "Telegram"],
  ["discord", "Discord"],
  ["slack", "Slack"],
  ["signal", "Signal"],
  ["sms", "SMS"],
  ["imessage", "iMessage"],
  ["email", "Email"],
  ["forum", "Forum"],
  ["social_media", "Social media"],
  ["other", "Other"],
];
export const REGISTERS: [WritingRegister, string][] = [
  ["chat", "Chat"],
  ["email", "Email"],
  ["forum_post", "Forum post"],
  ["social_post", "Social post"],
  ["sms", "SMS"],
  ["other", "Other"],
];
export const PLATFORM_TEXT = Object.fromEntries(PLATFORMS) as Record<string, string>;
export const REGISTER_TEXT = Object.fromEntries(REGISTERS) as Record<string, string>;
// The platform an exhibit format names (as the service reads it); a mapped CSV names none.
export const FORMAT_PLATFORM: Record<string, Platform> = { whatsapp: "whatsapp", telegram: "telegram", discord: "discord", slack: "slack", email: "email" };

export const ELIGIBILITY: Record<string, { text: string; tone: RunStatus["tone"]; note: string }> = {
  unsupported: { text: "Unsupported: no score", tone: "danger", note: "The direction, its register pair or its calibration is not supported." },
  ineligible: { text: "Ineligible: no score", tone: "danger", note: "A provenance check failed." },
  insufficient: { text: "Insufficient material: no score", tone: "warn", note: "A side has too little material." },
  eligible: { text: "Eligible: still no score", tone: "warn", note: "Every check passed; no cross-platform score exists." },
};
export const CATEGORY: Record<string, string> = {
  direction: "Platform and direction",
  register: "Register",
  calibration: "Calibration",
  provenance: "Provenance",
  material: "Material",
};
export const CODE: Record<string, string> = {
  direction_supported: "Direction supported",
  direction_unsupported: "Direction unsupported",
  same_platform: "Same platform on both sides",
  platform_matches_format: "Platform matches the exhibit format",
  platform_declared_only: "Platform declared only",
  platform_conflicts_format: "Platform conflicts with the exhibit format",
  register_supported: "Register pair supported",
  register_unsupported: "Register unsupported",
  register_shift: "Register shift unsupported",
  calibration_available: "Calibration for this direction",
  calibration_missing: "Calibration missing for this direction",
  exhibit_missing: "Exhibit no longer in the case",
  exhibit_changed: "Exhibit changed since declared",
  exhibit_unreadable: "Exhibit unreadable",
  account_not_found: "Account not in the exhibit",
  same_exhibit: "Same exhibit on both sides",
  same_account: "Same account on both sides",
  shared_source: "Shared upstream source",
  copy_family_overlap: "Copied passages on both sides",
  copy_check_incomplete: "Copy check incomplete",
  provenance_clear: "No copied passage shared",
  material_sufficient: "Enough messages",
  insufficient_messages: "Too few messages",
};
export const SIDE: Record<string, string> = { known: "Known", questioned: "Questioned", both: "Both", method: "Method" };
export const SPECIMEN_PROBLEM: Record<string, string> = {
  consent_not_declared: "consent not declared",
  linkage_not_declared: "independent linkage not declared",
  previously_scored_in_final: "previously scored, in the final split",
  insufficient_messages: "too few messages",
  group_crosses_splits: "a group crosses splits",
};
export const UNIT_PROBLEM: Record<string, string> = {
  specimen_problem: "a specimen has a problem",
  same_specimen: "one specimen on both sides",
  same_platform: "same platform",
  crosses_splits: "crosses splits",
  shared_copy_family: "shared copy family",
  not_independent: "reuses a specimen already counted in this cell",
};
export const TRUTH: Record<string, string> = { same_writer: "Same writer", different_writer: "Different writer" };

export const dirText = (a: string, b: string) => `Known on ${PLATFORM_TEXT[a] ?? a}, questioned on ${PLATFORM_TEXT[b] ?? b}`;
export const problem = (e: unknown) => (e instanceof ApiError ? e.message : "The service could not be reached.");

