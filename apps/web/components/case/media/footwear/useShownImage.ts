"use client";

// The pixels of one image, only after the examiner asks, through the audited
// POST /artifacts/content (recorded in the case history before the bytes are sent). The bytes
// live in an object URL held here and are dropped on a new ref or unmount.
import { useEffect, useRef, useState } from "react";
import { errorText } from "@/lib/api/client";
import { artifactsApi, type ArtifactRef } from "@/lib/api/artifacts";

export type Shown = { status: "idle" } | { status: "loading" } | { status: "shown"; url: string } | { status: "failed"; message: string };

export function useShownImage(caseId: string, ref: ArtifactRef | null): [Shown, () => Promise<void>] {
  const [shown, setShown] = useState<Shown>({ status: "idle" });
  const urlRef = useRef<string | null>(null);
  const key = ref ? `${ref.file_id}:${ref.file_sha256}` : "";

  useEffect(() => {
    setShown({ status: "idle" });
    return () => {
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = null;
    };
  }, [key]);

  const show = async () => {
    if (!ref) return;
    setShown({ status: "loading" });
    try {
      const blob = await artifactsApi.content(caseId, ref);
      if (urlRef.current) URL.revokeObjectURL(urlRef.current);
      urlRef.current = URL.createObjectURL(blob);
      setShown({ status: "shown", url: urlRef.current });
    } catch (err) {
      setShown({ status: "failed", message: errorText(err, "The image could not be shown.") });
    }
  };
  return [shown, show];
}
