"use client";

import "@blocknote/mantine/style.css";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  BlockNoteSchema,
  createHeadingBlockSpec,
  defaultBlockSpecs,
  defaultStyleSpecs,
} from "@blocknote/core";
import {
  FileCaptionButton,
  FilePanel,
  FilePanelController,
  FilePreviewButton,
  FileReplaceButton,
  FormattingToolbar,
  FormattingToolbarController,
  getFormattingToolbarItems,
  NestBlockButton,
  TextAlignButton,
  UnnestBlockButton,
  UploadTab,
  useCreateBlockNote,
  useDictionary,
  type FilePanelProps,
  type FormattingToolbarProps,
} from "@blocknote/react";
import { BlockNoteView } from "@blocknote/mantine";

import { FieldError } from "@/components/ui/ErrorNotice";
import { FORM_INVALID_FIELD } from "@/components/ui/form-styles";
import { GifSplit } from "@/components/ui/GifSplit";
import { FIELD_TEXT } from "@/components/ui/Input";
import { cn } from "@/lib/cn";
import { ACCEPTED_EVIDENCE_IMAGE_MIME, GIF_MIME, MAX_GIF_FRAMES } from "@/lib/mediaTypes";
import { isSafeLinkHref } from "@/lib/proof";
import { gifFrameCount, gifRefusal } from "@/lib/proofImages";
import { uploadError, uploadProofImage } from "@/lib/sources";

interface RichTextEditorProps {
  onChange: (html: string) => void;
  /** Fires when proof image uploads start or all finish, so the host form holds writes while an
   *  image is still uploading. */
  onUploadingChange?: (uploading: boolean) => void;
  /** Stored HTML to start from. Read once at mount: pair with a `key` on the parent to re-seed. */
  initialContent?: string | null;
  /** False for a body stored without images (a collection's description): no image block, no
   * upload path. */
  allowImages?: boolean;
  /** Red invalid outline on the editor's box (FORM_INVALID_FIELD) for a caller whose submit refuses the body. */
  invalid?: boolean;
  /** No frame of its own: the caller's card is the frame (an event form's Proof, inside
   *  `ProofSection`, which carries the focus border and the red outline). Otherwise it is a
   *  field. */
  bare?: boolean;
}

type GifSplitShown = { host: HTMLElement; name: string; frames: number; done: boolean };

const { paragraph, bulletListItem, numberedListItem, quote, divider, codeBlock, image } =
  defaultBlockSpecs;
const { bold, italic, strike, code } = defaultStyleSpecs;

const IMAGE_MIMES = ACCEPTED_EVIDENCE_IMAGE_MIME.split(",");

// The picker and paste/drop read `fileBlockAccept`; BlockNote's default is `image/*`.
const proofImage = {
  ...image,
  implementation: {
    ...image.implementation,
    meta: { ...image.implementation.meta, fileBlockAccept: IMAGE_MIMES },
  },
};

// BlockNote turns a pasted or dropped file outside every block's `fileBlockAccept` into a `file`
// block, which neither schema has: the insert throws in a floating promise and the paste or drop
// does nothing visible. Refusing the transfer up front skips that path.
function refusesFiles(transfer: DataTransfer | null, allowImages: boolean): boolean {
  const files = Array.from(transfer?.files ?? []);
  return files.some((f) => !allowImages || !IMAGE_MIMES.includes(f.type));
}

// The blocks and styles the server's `sanitize.py` tag allowlist stores (h2, h3, lists,
// blockquote, pre, hr, img; strong, em, s, code); change both. Underline is left out: the server
// drops `<u>`.
const TEXT_BLOCKS = {
  paragraph,
  heading: createHeadingBlockSpec({ levels: [2, 3], defaultLevel: 2, allowToggleHeadings: false }),
  bulletListItem,
  numberedListItem,
  quote,
  divider,
  codeBlock,
};
const STYLES = { bold, italic, strike, code };

const SCHEMA_WITH_IMAGES = BlockNoteSchema.create({
  blockSpecs: { ...TEXT_BLOCKS, image: proofImage },
  styleSpecs: STYLES,
});

const SCHEMA_TEXT_ONLY = BlockNoteSchema.create({
  blockSpecs: TEXT_BLOCKS,
  styleSpecs: STYLES,
});

// The neutral scale and accent as CSS variables, so the editor follows the reader's theme and
// accent like every Tailwind utility does (`globals.css` remaps both). The wrapper paints the
// field's background.
const VIDIT_THEME = {
  colors: {
    editor: { text: "var(--color-neutral-300)", background: "transparent" },
    menu: { text: "var(--color-neutral-200)", background: "var(--color-neutral-900)" },
    tooltip: { text: "var(--color-neutral-200)", background: "var(--color-neutral-800)" },
    hovered: { text: "var(--color-neutral-100)", background: "var(--color-neutral-800)" },
    selected: { text: "var(--color-neutral-950)", background: "var(--color-orange-400)" },
    disabled: { text: "var(--color-neutral-500)", background: "var(--color-neutral-900)" },
    shadow: "#000000",
    border: "var(--color-neutral-700)",
    sideMenu: "var(--color-neutral-500)",
  },
  borderRadius: 6,
  fontFamily: "var(--font-sans)",
};

// Alignment and nesting do not survive the server allowlist. The replace button opens
// BlockNote's default file panel, whose Embed tab mints off-host image URLs the server refuses.
// With the preview off an image exports as a link, and a caption as `<figure>`, which the server
// drops or flattens. Matched by component, not by BlockNote's item keys, so a key rename can't
// let one back in.
const DROPPED_TOOLBAR_BUTTONS = new Set<unknown>([
  TextAlignButton,
  NestBlockButton,
  UnnestBlockButton,
  FileReplaceButton,
  FilePreviewButton,
  FileCaptionButton,
]);

function RichTextFormattingToolbar({ blockTypeSelectItems }: FormattingToolbarProps) {
  return (
    <FormattingToolbar>
      {getFormattingToolbarItems(blockTypeSelectItems).filter(
        (item) => !DROPPED_TOOLBAR_BUTTONS.has(item.type),
      )}
    </FormattingToolbar>
  );
}

// Upload only: images must live on the media host, so the Embed (URL) tab is gone.
function UploadOnlyFilePanel({ blockId }: FilePanelProps) {
  const dict = useDictionary();
  return (
    <FilePanel
      blockId={blockId}
      tabs={[
        {
          name: dict.file_panel.upload.title,
          tabPanel: <UploadTab blockId={blockId} setLoading={() => {}} />,
        },
      ]}
    />
  );
}

/**
 * The BlockNote rich-text editor, HTML in and out, for an event's proof and a collection's
 * description: one editor, so marks, lists and link rules stay the same in both.
 *
 * In a proof, a picked image stages at once through `POST /uploads` with `purpose=proof` and
 * inserts its `storage_url` directly into the block (see `docs/design.md`, rich text). A GIF
 * splits into one PNG per frame on the server, inserting sibling image blocks in frame order.
 * `allowImages={false}` drops the image block for a body stored without images (a collection's
 * description).
 */
export default function RichTextEditor({
  onChange,
  onUploadingChange,
  initialContent,
  allowImages = true,
  invalid = false,
  bare = false,
}: RichTextEditorProps) {
  const seedingRef = useRef(false);
  const pendingUploadsRef = useRef(0);
  const onUploadingChangeRef = useRef(onUploadingChange);
  useEffect(() => {
    onUploadingChangeRef.current = onUploadingChange;
  }, [onUploadingChange]);

  const [refusal, setRefusal] = useState<string | null>(null);
  const [split, setSplit] = useState<GifSplitShown | null>(null);

  const removeBlockSoon = (blockId: string | undefined) => {
    if (blockId) setTimeout(() => editor.removeBlocks([blockId]));
  };

  // Stage a picked image or GIF through `POST /uploads` (`purpose=proof`). A multi-frame GIF
  // splits on the server: the first frame fills the picking block and the rest follow it, while
  // the block shows the split status. Both block edits wait a task, past BlockNote's own update
  // of the picking block.
  const uploadFile = async (file: File, blockId?: string) => {
    setRefusal(null);
    let gifFrames: number | null = null;
    if (file.type === GIF_MIME) {
      gifFrames = gifFrameCount(new Uint8Array(await file.arrayBuffer()));
      const refused = gifRefusal(gifFrames, MAX_GIF_FRAMES);
      if (refused !== null || gifFrames === null) {
        setRefusal(refused);
        removeBlockSoon(blockId);
        return "";
      }
      if (gifFrames > 1) showSplit(blockId, file.name, gifFrames, false);
    }

    pendingUploadsRef.current += 1;
    if (pendingUploadsRef.current === 1) onUploadingChangeRef.current?.(true);
    try {
      const staged = await uploadProofImage(file);
      setSplit(null);
      if (staged.length === 0) {
        removeBlockSoon(blockId);
        return "";
      }
      const [first, ...rest] = staged;
      if (blockId && rest.length > 0) {
        setTimeout(() => {
          editor.insertBlocks(
            rest.map((item) => ({ type: "image" as const, props: { url: item.storage_url } })),
            blockId,
            "after",
          );
          showSplit(blockId, file.name, staged.length, true);
        });
      }
      return first.storage_url;
    } catch (err) {
      setSplit(null);
      setRefusal(uploadError(err));
      removeBlockSoon(blockId);
      return "";
    } finally {
      if (pendingUploadsRef.current > 0) {
        pendingUploadsRef.current -= 1;
        if (pendingUploadsRef.current === 0) onUploadingChangeRef.current?.(false);
      }
    }
  };

  // The image block's own box shows the split while it runs and the line once it lands. BlockNote
  // owns that box and replaces its children when an upload ends, so the split renders into a host
  // of its own, which React always finds its nodes in.
  const showSplit = (blockId: string | undefined, name: string, frames: number, done: boolean) => {
    const slot =
      blockId &&
      editor.domElement?.querySelector(`[data-id="${blockId}"] .bn-file-block-content-wrapper`);
    if (!slot) return;
    const host = document.createElement("div");
    slot.appendChild(host);
    setSplit({ host, name, frames, done });
  };
  useEffect(() => {
    if (!split) return;
    const { host } = split;
    return () => host.remove();
  }, [split]);

  useEffect(() => {
    return () => {
      if (pendingUploadsRef.current > 0) {
        pendingUploadsRef.current = 0;
        onUploadingChangeRef.current?.(false);
      }
    };
  }, []);

  const editor = useCreateBlockNote({
    schema: allowImages ? SCHEMA_WITH_IMAGES : SCHEMA_TEXT_ONLY,
    links: { isValidLink: isSafeLinkHref },
    uploadFile: allowImages ? uploadFile : undefined,
    pasteHandler: ({ event, defaultPasteHandler }) =>
      refusesFiles(event.clipboardData, allowImages) || defaultPasteHandler(),
    // Drop has no public hook. A direct editor prop runs before BlockNote's own drop plugin, and
    // its drop cursor still clears on the event.
    _tiptapOptions: {
      editorProps: {
        handleDOMEvents: {
          drop: (_view, event) => {
            if (!refusesFiles(event.dataTransfer, allowImages)) return false;
            event.preventDefault();
            return true;
          },
        },
      },
    },
  });

  // Seed once; the parent re-keys to re-seed.
  useEffect(() => {
    if (initialContent) {
      seedingRef.current = true;
      editor.replaceBlocks(editor.document, editor.tryParseHTMLToBlocks(initialContent));
      seedingRef.current = false;
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editor]);

  const emit = () => {
    if (seedingRef.current) return;
    // BlockNote writes U+FFFC into an empty block so it survives its own round trip; it is not text.
    const html = editor.blocksToHTMLLossy(editor.document).replaceAll("\uFFFC", "");
    onChange(html);
  };

  return (
    // BlockNote's link popover is a form that prevents its default but lets the submit bubble
    // through the React tree (portals included) to a host form, which would then save without the
    // link.
    <div
      onSubmit={(e) => e.stopPropagation()}
      className={cn(
        bare
          ? // Inside `ProofSection`, which is the frame: no inline padding of BlockNote's own, so
            // the text starts where the event page's proof text starts. The side menu floats into
            // the card's padding.
            "[&_.bn-editor]:px-0"
          : cn(
              "rounded-sm border border-neutral-700 bg-neutral-800 py-2 focus-within:border-orange-500",
              invalid && FORM_INVALID_FIELD,
            ),
        FIELD_TEXT,
      )}
    >
      <BlockNoteView
        editor={editor}
        theme={VIDIT_THEME}
        // BlockNote pins 16px on its root; inherit the field text size instead. A block showing a
        // GIF split hides BlockNote's own upload text.
        className="[&_.bn-default-styles]:[font-size:inherit] [&_.bn-editor]:min-h-[184px] [&_.bn-file-block-content-wrapper:has([role=status])>.bn-file-loading-preview]:hidden"
        formattingToolbar={false}
        filePanel={false}
        onChange={emit}
      >
        <FormattingToolbarController formattingToolbar={RichTextFormattingToolbar} />
        <FilePanelController filePanel={UploadOnlyFilePanel} />
      </BlockNoteView>
      {split &&
        createPortal(
          <GifSplit name={split.name} frames={split.frames} done={split.done} />,
          split.host,
        )}
      <FieldError alert>{refusal}</FieldError>
    </div>
  );
}
