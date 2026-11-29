"use client";

import { useEffect, useState } from "react";
import Image from "next/image";

import { FileManager, type FileManagerItem } from "@/components/ui/FileManager";
import { MediaDownloadButton } from "@/components/ui/MediaDownloadButton";
import { MediaLightboxBody } from "@/components/ui/MediaLightbox";
import { FILE_UNAVAILABLE, TileNotice } from "@/components/ui/TileNotice";
import { ACCEPTED_MEDIA_MIME } from "@/lib/mediaTypes";
import { displayUrlsFor, posterFrameUrl } from "@/lib/mediaUrls";
import type { Media } from "@/types";

function VideoTile({ src }: { src: string }) {
  // Comparing against `src` resets the error verdict automatically when the source swaps.
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  if (failedSrc === src) return <TileNotice>{FILE_UNAVAILABLE}</TileNotice>;
  return (
    <video
      src={posterFrameUrl(src)}
      preload="metadata"
      playsInline
      className="h-full w-full object-cover"
      muted
      onError={() => setFailedSrc(src)}
    />
  );
}

interface MediaManagerProps {
  file: Media | File | null;
  onRemove?: () => void;
  onAdd?: (file: File) => void;
  isGraphic?: boolean;
}

export function MediaManager({ file, onRemove, onAdd, isGraphic = false }: MediaManagerProps) {
  const picked = file instanceof File ? file : null;
  const [preview, setPreview] = useState<{ file: File; url: string } | null>(null);
  useEffect(() => {
    if (!picked) return;
    const url = URL.createObjectURL(picked);
    setPreview({ file: picked, url });
    return () => URL.revokeObjectURL(url);
  }, [picked]);
  const pickedUrl = picked && preview?.file === picked ? preview.url : null;

  let item: FileManagerItem | null = null;
  if (file && !(file instanceof File)) {
    item = {
      key: file.id,
      content:
        file.kind === "image" ? (
          <Image
            src={displayUrlsFor(file).hero}
            alt=""
            fill
            sizes="(min-width: 768px) 50vw, 100vw"
            className="object-cover"
          />
        ) : (
          <VideoTile src={file.storage_url} />
        ),
      onRemove,
      removeLabel: "Remove media",
      viewContent: <MediaLightboxBody source={file} />,
      viewActions: file.kind === "image" ? <MediaDownloadButton source={file} /> : undefined,
      viewLabel: file.kind === "image" ? "View image" : "Play video",
      gated: isGraphic,
    };
  } else if (picked && pickedUrl) {
    const video = picked.type.startsWith("video/");
    item = {
      key: `${picked.name}-0`,
      content: video ? (
        <VideoTile src={pickedUrl} />
      ) : (
        // Object-URL bytes cannot pass through Next.js image optimization.
        // eslint-disable-next-line @next/next/no-img-element
        <img src={pickedUrl} alt={picked.name} className="h-full w-full object-cover" />
      ),
      onRemove,
      removeLabel: "Remove file",
      viewContent: (
        <MediaLightboxBody
          source={{ src: pickedUrl, kind: video ? "video" : "image", filename: picked.name }}
          alt={picked.name}
        />
      ),
      viewLabel: video ? "Play video" : "View image",
    };
  }

  return (
    <FileManager
      item={item}
      onAddFile={onAdd}
      accept={ACCEPTED_MEDIA_MIME}
      addLabel="Add media"
      layout="grid"
    />
  );
}
