import { type FormEvent } from "react";
import { act, fireEvent, render, waitFor, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { en } from "@blocknote/core/locales";
import type { useCreateBlockNote } from "@blocknote/react";

import { FORM_INVALID_FIELD } from "@/components/ui/form-styles";
import { ApiError } from "@/lib/api";
import type { Upload } from "@/lib/sources";
import { tinyGif } from "@/test/gif";

import RichTextEditor from "./RichTextEditor";

// The created editor, so a test drives edits through BlockNote's own API (jsdom has no typing).
let editor: ReturnType<typeof useCreateBlockNote>;
vi.mock("@blocknote/react", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@blocknote/react")>();
  return {
    ...actual,
    useCreateBlockNote: (...args: Parameters<typeof actual.useCreateBlockNote>) =>
      (editor = actual.useCreateBlockNote(...args)),
  };
});

const uploadProofImage = vi.hoisted(() => vi.fn());
vi.mock("@/lib/sources", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sources")>()),
  uploadProofImage,
}));

// The toolbar positions itself from the selection's rects, which jsdom's Range does not implement.
beforeAll(() => {
  Range.prototype.getClientRects = () => [] as unknown as DOMRectList;
  Range.prototype.getBoundingClientRect = () => new DOMRect();
});

beforeEach(() => {
  uploadProofImage.mockReset();
});

const png = (name: string) => new File(["x"], name, { type: "image/png" });
const staged = (id: string, name = `${id}.png`): Upload => ({
  id,
  kind: "image",
  purpose: "proof",
  sha256: "0".repeat(64),
  original_filename: name,
  storage_url: `https://cdn.test/proof/u1/${name}`,
  expires_at: "2099-01-01T00:00:00Z",
});

describe("RichTextEditor", () => {
  it("seeds from stored HTML without emitting it back", async () => {
    const onChange = vi.fn();
    const { container } = render(
      <RichTextEditor onChange={onChange} initialContent="<p>Anchor <strong>points</strong></p>" />,
    );
    await waitFor(() => expect(container.querySelector("strong")).toHaveTextContent("points"));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("wears the shared invalid outline when the caller flags it", () => {
    const { container, rerender } = render(<RichTextEditor onChange={() => {}} />);
    const box = () => container.firstElementChild as HTMLElement;
    expect(box().className).not.toContain(FORM_INVALID_FIELD);

    rerender(<RichTextEditor onChange={() => {}} invalid />);
    expect(box().className).toContain(FORM_INVALID_FIELD);
  });

  it("stages a picked image through POST /uploads and emits its storage_url in HTML", async () => {
    const onChange = vi.fn();
    const onUploadingChange = vi.fn();
    const uploaded = staged("p1", "kept.png");
    uploadProofImage.mockResolvedValueOnce([uploaded]);
    render(<RichTextEditor onChange={onChange} onUploadingChange={onUploadingChange} />);
    const file = png("kept.png");

    await act(async () => {
      const url = await editor.uploadFile!(file);
      editor.replaceBlocks(editor.document, [
        { type: "paragraph", content: "Ruins north of the rail yard" },
        { type: "paragraph" },
        { type: "image", props: { url: url as string } },
      ]);
    });

    expect(uploadProofImage).toHaveBeenCalledWith(file);
    expect(onUploadingChange).toHaveBeenNthCalledWith(1, true);
    expect(onUploadingChange).toHaveBeenLastCalledWith(false);
    const html = onChange.mock.lastCall![0] as string;
    expect(html).toContain("Ruins north of the rail yard");
    expect(html).toContain(uploaded.storage_url);
    expect(html).not.toContain("\uFFFC");
  });

  it("removes the block and prints the refusal when staging fails", async () => {
    uploadProofImage.mockRejectedValueOnce(new ApiError("Too many", 429, "too_many_uploads"));
    const onUploadingChange = vi.fn();
    const { findByRole } = render(
      <RichTextEditor onChange={() => {}} onUploadingChange={onUploadingChange} />,
    );

    await act(async () => {
      editor.replaceBlocks(editor.document, [{ type: "image" }]);
      const blockId = editor.document[0].id;
      const url = await editor.uploadFile!(png("bad.png"), blockId);
      expect(url).toBe("");
      await new Promise((done) => setTimeout(done));
    });

    expect(await findByRole("alert")).toHaveTextContent(/too many staged files/i);
    expect(editor.document.some((b: { type: string }) => b.type === "image")).toBe(false);
    expect(onUploadingChange).toHaveBeenLastCalledWith(false);
  });

  describe("a GIF", () => {
    const gif = (frames: number) =>
      new File([tinyGif(frames)], "scan.gif", { type: "image/gif" });

    // What BlockNote does with a pick: an empty image block, then the URL `uploadFile` answers.
    async function pick(file: File) {
      let url = "";
      await act(async () => {
        editor.replaceBlocks(editor.document, [{ type: "image" }]);
        const blockId = editor.document[0].id;
        url = (await editor.uploadFile!(file, blockId)) as string;
        if (editor.getBlock(blockId)) editor.updateBlock(blockId, { props: { url } });
        await new Promise((done) => setTimeout(done));
      });
      return url;
    }

    it("goes in as one image per frame returned by the server, in frame order", async () => {
      const frames = [1, 2, 3, 4].map((n) => staged(`f${n}`, `scan-${n}.png`));
      uploadProofImage.mockResolvedValueOnce(frames);
      const onChange = vi.fn();
      render(<RichTextEditor onChange={onChange} />);

      expect(await pick(gif(4))).toBe(frames[0].storage_url);
      expect(uploadProofImage).toHaveBeenCalledTimes(1);
      const images = editor.document.filter((b: { type: string }) => b.type === "image");
      expect(images).toHaveLength(4);
      expect(images.map((b: { props: { url: string } }) => b.props.url)).toEqual(
        frames.map((f) => f.storage_url),
      );
    });

    it("shows the split in the block that picked it, then says what it became", async () => {
      let finish: (uploads: Upload[]) => void = () => {};
      uploadProofImage.mockReturnValueOnce(new Promise<Upload[]>((done) => (finish = done)));
      const { container } = render(<RichTextEditor onChange={() => {}} />);
      let blockId = "";
      let url: Promise<unknown> = Promise.resolve();
      act(() => {
        editor.replaceBlocks(editor.document, [{ type: "image" }]);
        blockId = editor.document[0].id;
        url = editor.uploadFile!(gif(3), blockId) as Promise<unknown>;
      });
      const block = () => container.querySelector<HTMLElement>(`[data-id="${blockId}"]`)!;

      await waitFor(() =>
        expect(within(block()).getByRole("status")).toHaveTextContent(
          "Splitting scan.gif into 3 frames…",
        ),
      );

      await act(async () => {
        finish([1, 2, 3].map((n) => staged(`f${n}`, `scan-${n}.png`)));
        editor.updateBlock(blockId, { props: { url: (await url) as string } });
        await new Promise((done) => setTimeout(done));
      });
      expect(editor.document.filter((b: { type: string }) => b.type === "image")).toHaveLength(3);
      expect(within(block()).getByRole("status")).toHaveTextContent("scan.gif became 3 images.");
      expect(container).not.toHaveTextContent("Splitting");
    });

    it("is refused past six frames without uploading, leaving no image and saying why", async () => {
      const { findByRole, queryByText } = render(<RichTextEditor onChange={() => {}} />);
      expect(await pick(gif(7))).toBe("");

      expect(await findByRole("alert")).toHaveTextContent(
        "This GIF holds 7 frames, and a GIF may hold at most 6. Insert a GIF of 6 frames or fewer.",
      );
      expect(editor.document.some((b: { type: string }) => b.type === "image")).toBe(false);
      expect(uploadProofImage).not.toHaveBeenCalled();
      expect(queryByText(/Splitting|became/)).toBeNull();
    });
  });

  it("keeps an image out of a text-only body", async () => {
    const seed = '<p>Before</p><img src="https://cdn.test/p.jpg"><p>After</p>';
    const images = render(<RichTextEditor onChange={() => {}} initialContent={seed} />).container;
    const textOnly = render(
      <RichTextEditor onChange={() => {}} initialContent={seed} allowImages={false} />,
    ).container;

    await waitFor(() => expect(textOnly).toHaveTextContent("After"));
    expect(images.querySelector('[data-content-type="image"]')).not.toBeNull();
    expect(textOnly.querySelector('[data-content-type="image"]')).toBeNull();
  });

  // jsdom has no DataTransfer: the fields BlockNote and the guard read.
  const fileTransfer = (file: File) => ({
    types: ["Files"],
    files: [file],
    items: [{ kind: "file", type: file.type, getAsFile: () => file }],
    getData: () => "",
  });

  it.each([
    ["an image into a text-only body", png("frame.png"), false],
    ["a file outside the image allowlist", new File(["x"], "notes.pdf", { type: "application/pdf" }), true],
  ])("ignores a pasted or dropped file: %s", async (_name, file, allowImages) => {
    const onChange = vi.fn();
    const { container } = render(
      <RichTextEditor onChange={onChange} initialContent="<p>Kept</p>" allowImages={allowImages} />,
    );
    await waitFor(() => expect(container).toHaveTextContent("Kept"));
    const body = container.querySelector<HTMLElement>(".bn-editor")!;

    await act(async () => {
      editor.setTextCursorPosition(editor.document[0], "end");
      expect(fireEvent.paste(body, { clipboardData: fileTransfer(file) })).toBe(false);
      expect(fireEvent.drop(body, { dataTransfer: fileTransfer(file) })).toBe(false);
    });

    expect(editor.document).toHaveLength(1);
    expect(editor.document[0].type).toBe("paragraph");
    expect(onChange).not.toHaveBeenCalled();
  });

  it("adds a link on Enter in the link popover without submitting the host form", async () => {
    const hostSubmit = vi.fn((e: FormEvent) => e.preventDefault());
    const onChange = vi.fn();
    const { container, findByPlaceholderText } = render(
      <form onSubmit={hostSubmit}>
        <RichTextEditor onChange={onChange} initialContent="<p>Anchor points</p>" />
      </form>,
    );
    await waitFor(() => expect(container).toHaveTextContent("Anchor points"));
    act(() => {
      editor.focus();
      editor._tiptapEditor.commands.setTextSelection({ from: 1, to: 7 });
    });
    const linkButton = container.ownerDocument.querySelector<HTMLElement>(
      `.bn-formatting-toolbar button[aria-label="${en.formatting_toolbar.link.tooltip}"]`,
    )!;
    act(() => linkButton.click());
    const url = await findByPlaceholderText(en.link_toolbar.form.url_placeholder);

    fireEvent.change(url, { target: { value: "https://example.org" } });
    fireEvent.submit(url.closest("form")!);

    expect(hostSubmit).not.toHaveBeenCalled();
    await waitFor(() =>
      expect(onChange).toHaveBeenLastCalledWith(
        expect.stringContaining('<a href="https://example.org"'),
      ),
    );
  });

  describe("formatting toolbar", () => {
    const t = en.formatting_toolbar;
    const dropped = [
      t.align_left.tooltip,
      t.align_center.tooltip,
      t.align_right.tooltip,
      t.nest.tooltip,
      t.unnest.tooltip,
      t.file_replace.tooltip.image,
      t.file_preview_toggle.tooltip,
      t.file_caption.tooltip,
    ];

    const toolbarLabels = async (container: HTMLElement, select: () => void) => {
      await waitFor(() => expect(editor.document).toHaveLength(2));
      act(select);
      return Array.from(
        container.ownerDocument.querySelectorAll(".bn-formatting-toolbar button"),
        (b) => b.getAttribute("aria-label"),
      );
    };

    it.each([
      [
        "selected text",
        () => editor._tiptapEditor.commands.setTextSelection({ from: 4, to: 9 }),
        t.bold.tooltip,
      ],
      [
        "a selected image",
        () => editor.setTextCursorPosition(editor.document[1]),
        t.file_delete.tooltip.image,
      ],
    ])("offers nothing the server drops for %s", async (_name, select, kept) => {
      const { container } = render(
        <RichTextEditor
          onChange={() => {}}
          initialContent='<p>Anchor points</p><img src="https://cdn.test/p.jpg">'
        />,
      );
      const labels = await toolbarLabels(container, () => {
        editor.focus();
        select();
      });
      expect(labels).toContain(kept);
      for (const label of dropped) expect(labels).not.toContain(label);
    });
  });
});
