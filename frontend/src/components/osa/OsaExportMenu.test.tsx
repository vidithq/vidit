import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "@/lib/api";
import { downloadEventsOsa } from "@/lib/osa";
import { OsaExportMenu } from "./OsaExportMenu";

describe("OsaExportMenu", () => {
  it("opens a popover with JSON and ZIP actions and closes after a successful export", async () => {
    const onExport = vi.fn().mockResolvedValue("event-e1.osa.json");
    render(<OsaExportMenu iconOnly onExport={onExport} />);

    const trigger = screen.getByRole("button", { name: "Export" });
    fireEvent.click(trigger);

    const dialog = screen.getByRole("dialog", { name: "Export" });
    expect(within(dialog).getByRole("button", { name: "OSA JSON (.osa.json)" })).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "OSA package (.osa.zip)" })).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "OSA JSON (.osa.json)" }));
    await waitFor(() => expect(onExport).toHaveBeenCalledWith("json"));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Export" })).toBeNull());
  });

  it("shows downloading state while busy and triggers ZIP export", async () => {
    let settle!: () => void;
    const onExport = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          settle = resolve;
        }),
    );
    render(<OsaExportMenu onExport={onExport} />);

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByRole("button", { name: "OSA package (.osa.zip)" }));

    expect(onExport).toHaveBeenCalledWith("zip");
    expect(screen.getByRole("button", { name: "Downloading…" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "OSA JSON (.osa.json)" })).toBeDisabled();

    settle();
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Export" })).toBeNull());
  });

  it("lets the reader dismiss a pending export and use the page, without a second export", async () => {
    let fail!: (err: unknown) => void;
    const onExport = vi.fn(
      () =>
        new Promise<void>((_, reject) => {
          fail = reject;
        }),
    );
    const onPageClick = vi.fn();
    render(
      <>
        <OsaExportMenu onExport={onExport} />
        <button type="button" onClick={onPageClick}>
          Elsewhere
        </button>
      </>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByRole("button", { name: "OSA package (.osa.zip)" }));
    fireEvent.click(screen.getByRole("button", { name: "Downloading…" }));
    expect(onExport).toHaveBeenCalledTimes(1);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog", { name: "Export" })).toBeNull();

    const elsewhere = screen.getByRole("button", { name: "Elsewhere" });
    fireEvent.mouseDown(elsewhere);
    fireEvent.click(elsewhere);
    expect(onPageClick).toHaveBeenCalledTimes(1);

    // Reopened while the check runs: the options stay disabled, so no second export starts.
    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    const json = screen.getByRole("button", { name: "OSA JSON (.osa.json)" });
    expect(json).toBeDisabled();
    fireEvent.click(json);
    expect(onExport).toHaveBeenCalledTimes(1);

    // Outside press dismisses it again; the failure that settles afterwards waits for a reopen.
    fireEvent.mouseDown(elsewhere);
    expect(screen.queryByRole("dialog", { name: "Export" })).toBeNull();
    await act(async () => {
      fail(new ApiError("No exportable events match the current filters.", 422, "no_exportable_events"));
    });
    expect(screen.queryByRole("alert")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No exportable events match the current filters.",
    );
    expect(screen.getByRole("button", { name: "OSA package (.osa.zip)" })).toBeEnabled();
  });

  it("does not move focus when an export settles after the popover was dismissed", async () => {
    let settle!: () => void;
    const onExport = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          settle = resolve;
        }),
    );
    render(
      <>
        <OsaExportMenu onExport={onExport} />
        <input aria-label="Search" />
      </>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByRole("button", { name: "OSA package (.osa.zip)" }));
    const search = screen.getByRole("textbox", { name: "Search" });
    fireEvent.mouseDown(search);
    search.focus();
    expect(screen.queryByRole("dialog", { name: "Export" })).toBeNull();

    await act(async () => settle());
    expect(search).toHaveFocus();
    expect(screen.queryByRole("dialog", { name: "Export" })).toBeNull();
  });

  it("keeps the popover open and displays an error when export fails", async () => {
    const onExport = vi
      .fn()
      .mockRejectedValue(
        new ApiError("No exportable events match the current filters.", 422, "no_exportable_events"),
      );
    render(<OsaExportMenu onExport={onExport} />);

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByRole("button", { name: "OSA JSON (.osa.json)" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "No exportable events match the current filters.",
    );
    expect(screen.getByRole("dialog", { name: "Export" })).toBeInTheDocument();
  });

  it("shows the export size refusal for an over-cap package and starts no download", async () => {
    const message = "This export is too large for one package. Narrow the selection or export JSON.";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: { code: "osa_export_too_large", message } }), {
        status: 413,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    try {
      render(<OsaExportMenu onExport={(format) => downloadEventsOsa(format)} />);

      fireEvent.click(screen.getByRole("button", { name: "Export" }));
      fireEvent.click(screen.getByRole("button", { name: "OSA package (.osa.zip)" }));

      expect(await screen.findByRole("alert")).toHaveTextContent(message);
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(/\/events\/osa\?format=zip$/),
        expect.anything(),
      );
      expect(click).not.toHaveBeenCalled();
      expect(screen.getByRole("dialog", { name: "Export" })).toBeInTheDocument();
    } finally {
      click.mockRestore();
      vi.unstubAllGlobals();
    }
  });
});
