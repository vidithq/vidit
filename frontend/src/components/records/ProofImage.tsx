"use client";

import { useState } from "react";
import { Expand } from "lucide-react";

import { Button } from "@/components/ui/Button";
import { GraphicContentGate } from "@/components/ui/GraphicContentGate";
import { MediaDownloadButton } from "@/components/ui/MediaDownloadButton";
import { MediaLightbox } from "@/components/ui/MediaLightbox";
import { FLOATING_CONTROL, HOVER_REVEAL } from "@/components/ui/styles";

/** Interactive image leaf rendered by `renderProof` (`ProofBody.tsx`). Plain `<img>` because
 *  allowlisted image URLs have unknown dimensions. */
export function ProofImage({
  src,
  alt,
  title,
  isGraphic = false,
}: {
  src: string;
  alt: string;
  title?: string;
  isGraphic?: boolean;
}) {
  const [open, setOpen] = useState(false);

  const figure = (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={alt ? `View image: ${alt}` : "View image"}
        className="block cursor-zoom-in"
      >
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={src}
          alt={alt}
          title={title}
          loading="lazy"
          referrerPolicy="no-referrer"
          className="my-3 max-w-full h-auto rounded-sm border border-neutral-800"
        />
      </button>
      <span
        className={`absolute right-2 top-5 z-10 flex items-center gap-1 ${HOVER_REVEAL}`}
      >
        <MediaDownloadButton source={{ src }} />
        <Button
          icon
          variant="ghost"
          className={FLOATING_CONTROL}
          aria-label="Expand image"
          title="Expand image"
          onClick={() => setOpen(true)}
        >
          <Expand size={16} />
        </Button>
      </span>
    </>
  );

  return (
    <span className="group relative inline-block">
      {isGraphic ? <GraphicContentGate>{figure}</GraphicContentGate> : figure}
      {open && (
        <MediaLightbox
          source={{ src, kind: "image" }}
          alt={alt}
          onClose={() => setOpen(false)}
        />
      )}
    </span>
  );
}
