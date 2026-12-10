import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// jsdom cannot mount the draw canvas (WebGL).
vi.mock("@/components/map/ZoneDrawMap", () => ({
  default: ({
    onChange,
  }: {
    onChange?: (state: {
      vertices: [number, number][];
      closed: boolean;
      selected: number | null;
    }) => void;
  }) => (
    <div data-testid="draw-map">
      <button
        type="button"
        onClick={() =>
          onChange?.({
            vertices: [
              [30, 10],
              [30.01, 10],
            ],
            closed: false,
            selected: null,
          })
        }
      >
        Draw open
      </button>
      <button
        type="button"
        onClick={() =>
          onChange?.({
            vertices: [
              [30, 10],
              [30.01, 10],
              [30.01, 10.01],
            ],
            closed: true,
            selected: null,
          })
        }
      >
        Draw closed
      </button>
    </div>
  ),
}));

import { push } from "@/test/navigationStub";
vi.mock("next/navigation", () => import("@/test/navigationStub"));

vi.mock("@/lib/sites", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sites")>()),
  saveSiteVersion: vi.fn(),
}));

import { saveSiteVersion } from "@/lib/sites";
import { OWNER } from "@/test/eventDetail";
import { siteContour, siteRow, siteSource } from "@/test/site";
import { SiteEditForm } from "./SiteEditForm";

const SITE = siteRow({
  name: "Depot North",
  version_no: 3,
  sources: [
    siteSource({
      captured_at: "2026-05-22T09:00:00Z",
      created_at: "2026-05-23T00:00:00Z",
    }),
  ],
  contours: [siteContour({ captured_at: "2026-05-22T09:00:00Z" })],
});

function renderForm() {
  render(<SiteEditForm site={SITE} owner={OWNER} initialSource={null} />);
  return screen.getByRole("button", { name: "Publish version 4" });
}

beforeEach(() => {
  vi.mocked(saveSiteVersion).mockResolvedValue(SITE);
});

describe("SiteEditForm", () => {
  it("counts nothing missing on an untouched form, and refuses its save as no change", () => {
    const save = renderForm();
    expect(save).not.toHaveAttribute("aria-describedby");
    expect(screen.queryByRole("button", { name: /missing/ })).toBeNull();

    fireEvent.click(save);
    expect(screen.getByRole("alert")).toHaveTextContent("Nothing changed since version 3.");
    expect(screen.queryByRole("dialog", { name: "Version note" })).toBeNull();
    expect(saveSiteVersion).not.toHaveBeenCalled();
  });

  it("asks for the version note on the first click and saves it with the edit", async () => {
    const save = renderForm();
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
      target: { value: "Depot South" },
    });
    fireEvent.click(save);
    const panel = screen.getByRole("dialog", { name: "Version note" });
    fireEvent.change(within(panel).getByLabelText("Version note"), {
      target: { value: "Renamed after the fire" },
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Publish version 4" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/sites/s1"));
    expect(saveSiteVersion).toHaveBeenCalledWith(
      "s1",
      expect.objectContaining({ version_no: 3, name: "Depot South", note: "Renamed after the fire" }),
    );
  });

  it("clears an abandoned open contour draft when switching sources so Publish is unblocked", async () => {
    const twoSources = siteRow({
      name: "Depot North",
      version_no: 3,
      sources: [
        siteSource({
          id: "src1",
          captured_at: "2026-05-22T09:00:00Z",
          created_at: "2026-05-23T00:00:00Z",
        }),
        siteSource({
          id: "src2",
          captured_at: "2026-05-20T09:00:00Z",
          created_at: "2026-05-21T00:00:00Z",
        }),
      ],
      contours: [siteContour({ source_id: "src1", captured_at: "2026-05-22T09:00:00Z" })],
    });

    render(<SiteEditForm site={twoSources} owner={OWNER} initialSource="src1" />);

    fireEvent.click(screen.getByRole("button", { name: "Draw open" }));
    expect(screen.getByRole("button", { name: /A closed contour/ })).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", {
        name: "Show the zone of the source of 20 May 2026 on the map",
      }),
    );

    expect(screen.queryByRole("button", { name: /missing/ })).toBeNull();
    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
      target: { value: "Depot East" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Publish version 4" }));
    const panel = screen.getByRole("dialog", { name: "Version note" });
    fireEvent.click(within(panel).getByRole("button", { name: "Publish version 4" }));

    await waitFor(() => expect(saveSiteVersion).toHaveBeenCalledTimes(1));
  });

  it("shows no inline predated-contour banner while editing and confirms on Publish with Version note in one dialog", async () => {
    const twoSources = siteRow({
      name: "Depot North",
      version_no: 3,
      sources: [
        siteSource({
          id: "src1",
          captured_at: "2026-05-22T09:00:00Z",
          created_at: "2026-05-23T00:00:00Z",
        }),
        siteSource({
          id: "src2",
          captured_at: "2026-05-20T09:00:00Z",
          created_at: "2026-05-21T00:00:00Z",
        }),
      ],
      contours: [siteContour({ source_id: "src1", captured_at: "2026-05-22T09:00:00Z" })],
    });

    render(<SiteEditForm site={twoSources} owner={OWNER} initialSource="src2" />);

    expect(screen.queryByText(/This source predates the current contour/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Draw closed" }));
    expect(screen.queryByText(/This source predates the current contour/)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish version 4" }));
    expect(saveSiteVersion).not.toHaveBeenCalled();

    const dialog = screen.getByRole("dialog", { name: "Contour predates the current zone" });
    expect(
      within(dialog).getByText(/This source predates the current contour, from 22 May 2026/),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(/holds from 20 May 2026 until then/)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(saveSiteVersion).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Publish version 4" }));
    const reopen = screen.getByRole("dialog", { name: "Contour predates the current zone" });
    fireEvent.change(within(reopen).getByLabelText("Version note"), {
      target: { value: "Added earlier footprint" },
    });
    fireEvent.click(within(reopen).getByRole("button", { name: "Publish anyway" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/sites/s1"));
    expect(saveSiteVersion).toHaveBeenCalledWith(
      "s1",
      expect.objectContaining({
        version_no: 3,
        note: "Added earlier footprint",
        contours: [expect.objectContaining({ source_id: "src2" })],
      }),
    );
  });

  it("combines predated contour and mismatched archived snapshot warnings in one dialog for an added source", async () => {
    render(<SiteEditForm site={SITE} owner={OWNER} initialSource={null} />);

    fireEvent.click(screen.getByRole("button", { name: "Add a source" }));
    fireEvent.change(screen.getByLabelText("Captured"), { target: { value: "2026-05-18" } });
    fireEvent.change(screen.getByLabelText("Source 2 link 1"), {
      target: { value: "https://browser.dataspace.copernicus.eu/scene-1" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: "Archive source 2, browser.dataspace.copernicus.eu" }),
    );
    fireEvent.change(
      screen.getByLabelText("Archived copy of source 2, browser.dataspace.copernicus.eu"),
      {
        target: {
          value: "https://web.archive.org/web/20260601120000/https://elsewhere.test/wrong",
        },
      },
    );
    fireEvent.click(screen.getByRole("button", { name: "Draw closed" }));

    expect(screen.queryByText(/This source predates the current contour/)).toBeNull();
    expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish version 4" }));
    const dialog = screen.getByRole("dialog", { name: "Contour predates the current zone" });
    expect(
      within(dialog).getByText(/This source predates the current contour, from 22 May 2026/),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText("Archived snapshot looks like another link"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Publish anyway" }));
    await waitFor(() => expect(saveSiteVersion).toHaveBeenCalledTimes(1));
  });

  it("does not show the predated contour dialog when an added older source has no drawn contour", async () => {
    render(<SiteEditForm site={SITE} owner={OWNER} initialSource={null} />);

    fireEvent.click(screen.getByRole("button", { name: "Add a source" }));
    fireEvent.change(screen.getByLabelText("Captured"), { target: { value: "2026-05-18" } });
    fireEvent.change(screen.getByLabelText("Source 2 link 1"), {
      target: { value: "https://browser.dataspace.copernicus.eu/scene-1" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Publish version 4" }));
    const panel = screen.getByRole("dialog", { name: "Version note" });
    expect(screen.queryByText(/predates the current contour/i)).toBeNull();
    fireEvent.click(within(panel).getByRole("button", { name: "Publish version 4" }));
    await waitFor(() => expect(saveSiteVersion).toHaveBeenCalledTimes(1));
  });
});
