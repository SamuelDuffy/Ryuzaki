// Analysis > Multimedia examination: its sub-tools. One URL key (`mt`) picks the tool; the item
// is the shared artifact selection (`x`) or, for the sector check, a record exhibit (`mx`).
import type { ArtifactKind } from "@/lib/api/artifacts";
import type { ValidationStatus } from "@/components/ui";

export type ToolId = "video" | "plane" | "sectors" | "metadata" | "audio" | "footwear" | "playback";

export type Tool = {
  id: ToolId;
  label: string;
  /** Roadmap reference, for the notes and help. */
  ref: string;
  kind: ArtifactKind;
  status: ValidationStatus;
  /** The unmet gate of an experimental tool (shown in its outlined notice). */
  gate?: string;
  summary: string;
  help: string;
  shortcut: string;
};

export const TOOLS: Tool[] = [
  {
    id: "video",
    label: "Video timing",
    ref: "BT02",
    kind: "video",
    status: "experimental",
    gate: "Frame times as the container states them; not verified against a clock, and no frame is decoded.",
    summary: "Per-stream timing map of an MP4 exhibit, its gaps, and frame correspondence with a declared original.",
    help: "Read from the container's tables only (no playback, no decoding). Interval findings are withheld, with the reason, when a stream's timing map is not available. Frame locators are checked against the exhibit as it was added.",
    shortcut: "1",
  },
  {
    id: "plane",
    label: "Single-plane photogrammetry",
    ref: "BT04",
    kind: "image",
    status: "experimental",
    gate: "Lengths on one declared plane from your control points; uncalibrated without them and not validated on casework.",
    summary: "Lengths on one flat plane of an image, each with a 95% interval, from control points you declare.",
    help: "You place control points with known plane coordinates, the lengths to measure and held-out check lengths. The plane is fitted from the controls only; a length is withheld, with the reason, when it is off the plane, outside the controls or too uncertain. Nothing is detected in the image.",
    shortcut: "2",
  },
  {
    id: "sectors",
    label: "Cell-sector consistency",
    ref: "BT05",
    kind: "record",
    status: "experimental",
    gate: "Agreement with a dated inventory under the zones you declare; not a handset location and never an attribution.",
    summary: "Whether each carrier record's site and sector agree with a dated site/sector inventory at its time.",
    help: "You name the columns and the time zone of each file. Conflicts, overlapping dates, clock changes, unresolved changes and missing history are ambiguous or not decided, never guessed.",
    shortcut: "3",
  },
  {
    id: "metadata",
    label: "Image metadata",
    ref: "RP07",
    kind: "image",
    status: "descriptive",
    summary: "An image's dimensions, hash, EXIF capture time with its offset status, and its preview derivative.",
    help: "Metadata only, read without fetching the pixels. A capture time with no recorded offset is device-clock time and is never placed on UTC.",
    shortcut: "4",
  },
  {
    id: "audio",
    label: "Audio",
    ref: "BT03",
    kind: "audio",
    status: "descriptive",
    summary: "A WAV recording's format, its original samples played back, a deterministic waveform and energy overview, and your marks and notes on exact sample ranges.",
    help: "Format facts are read from the file's own chunks; playback is the original bytes (audited), never re-encoded; the overview is a versioned reduction of the samples. Nothing is detected or flagged: a possible-discontinuity mark is your observation, with a reason from a closed list.",
    shortcut: "5",
  },
  {
    id: "footwear",
    label: "Footwear comparison",
    ref: "BT06",
    kind: "image",
    status: "experimental",
    gate: "Examiner-marked comparison only: no retrieval, ranking or source attribution, and the quality limits are not validated on casework.",
    summary: "A questioned impression beside a reference you choose: declarations, image quality, point-pair alignment, marked regions and the gallery's stated limits.",
    help: "You declare each image as a questioned impression or a known reference with its lineage, and link format copies to their original. Quality states come from your coverage and scale marks and two versioned pixel measures. The alignment is fitted from your point pairs only. Nothing proposes, ranks or attributes a reference.",
    shortcut: "6",
  },
  {
    id: "playback",
    label: "Playback",
    ref: "FF03",
    kind: "video",
    status: "descriptive",
    summary: "An MP4 exhibit's original bytes played by your browser, seeking natively to a cited frame, with the bytes read shown; a declared proxy plays only when you ask, with its time mapping.",
    help: "Offered when every stream's codec is in the declared playback set (H.264, VP9, AV1 video; AAC, Opus audio) and the file is whole. Opening is recorded as a view. The player reads bounded byte ranges, never the whole file at once. A proxy is a separate exhibit declared as a transcode of the original; the original is never replaced. Nothing is decoded or re-encoded by Ryuzaki.",
    shortcut: "7",
  },
];

export const toolById = (id: string | undefined): Tool => TOOLS.find((t) => t.id === id) ?? (TOOLS[0] as Tool);
