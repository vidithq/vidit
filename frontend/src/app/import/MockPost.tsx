import type { ReactNode } from "react";
import Image from "next/image";
import { ImageIcon, Play } from "lucide-react";
import { X_BOT_HANDLE } from "@/lib/api-constants";

// A fake X post in X's dark card, so a guide can show a post's shape. Used by the
// import guide (`/import`) and the bot guide (`/bot`); the composition mirrors the bot beat of the promo
// video. The analyst is a placeholder identity.
//
// Illustration only: the "links" are coloured spans (<MockPostLink>), not
// anchors, since the posts do not exist.

/** The one fake analyst every guide attributes its examples to. */
export const MOCK_ANALYST = {
  name: "analyst",
  handle: "@analyst",
  avatar: "bg-neutral-700",
} as const;

export const MOCK_BOT = {
  name: "Vidit",
  handle: `@${X_BOT_HANDLE}`,
  avatar: "bg-black",
  // The bot's profile picture on X.
  picture: "/import/viditbot-avatar.webp",
} as const;

export function MockPostLink({ children }: { children: ReactNode }) {
  return <span className="text-sky-500">{children}</span>;
}

function Attachment({
  kind,
  label,
}: {
  kind: "video" | "image";
  label: ReactNode;
}) {
  return (
    <div className="flex h-24 items-center justify-center rounded-xl border border-neutral-800 bg-neutral-900">
      <span className="flex flex-col items-center gap-1.5 text-neutral-500">
        <span className="flex size-8 items-center justify-center rounded-full border border-neutral-700 bg-neutral-900">
          {kind === "video" ? <Play size={14} /> : <ImageIcon size={14} />}
        </span>
        <span className="text-[11px]">{label}</span>
      </span>
    </div>
  );
}

export function MockPost({
  name,
  handle,
  avatar,
  picture,
  replyingTo,
  media,
  quoted,
  children,
}: {
  name: string;
  handle: string;
  /** A background class; the initial rides on top. */
  avatar: string;
  /** A profile picture, in place of the initial. */
  picture?: string;
  /** Handle this post answers, shown in the byline. */
  replyingTo?: string;
  media?: { kind: "video" | "image"; label: ReactNode };
  quoted?: {
    handle: string;
    text: ReactNode;
    media?: { kind: "video" | "image"; label: ReactNode };
  };
  children: ReactNode;
}) {
  return (
    <div className="rounded-2xl border border-neutral-800 bg-black p-4 text-left">
      <div className="flex items-center gap-2.5">
        <span
          className={`flex size-10 shrink-0 items-center justify-center overflow-hidden rounded-full text-sm font-bold text-white ${avatar}`}
        >
          {picture ? (
            <Image src={picture} alt="" width={40} height={40} />
          ) : (
            name.slice(0, 1)
          )}
        </span>
        <div className="min-w-0 leading-tight">
          <p className="truncate text-[15px] font-bold text-neutral-100">
            {name}
          </p>
          {/* Wraps: an ellipsis on a long byline reads as broken. */}
          <p className="text-[13px] text-neutral-500">
            {handle}
            {replyingTo && (
              <>
                {" "}
                · replying to <MockPostLink>{replyingTo}</MockPostLink>
              </>
            )}
          </p>
        </div>
      </div>
      {/* `overflow-wrap:anywhere`, as on the proof body: a long mock link sets
          the column's min-content width and pushed the guide's case grid past
          its track on a phone. */}
      <div className="mt-2.5 whitespace-pre-line text-[14px] leading-[21px] text-neutral-100 [overflow-wrap:anywhere]">
        {children}
      </div>
      {quoted && (
        <div className="mt-3 rounded-xl border border-neutral-800 p-3">
          <p className="text-[13px] text-neutral-500">{quoted.handle}</p>
          <p className="mt-1 whitespace-pre-line text-[13px] leading-[19px] text-neutral-100">
            {quoted.text}
          </p>
          {quoted.media && (
            <div className="mt-2">
              <Attachment {...quoted.media} />
            </div>
          )}
        </div>
      )}
      {media && (
        <div className="mt-3">
          <Attachment {...media} />
        </div>
      )}
    </div>
  );
}
