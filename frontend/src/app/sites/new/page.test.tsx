import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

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
vi.mock("@/hooks/useRequireAuth", () => import("@/test/requireAuthStub"));
vi.mock("@/contexts/MapStateContext", () => ({
  useMapState: () => ({ viewState: { latitude: 48.5, longitude: 35, zoom: 5 } }),
}));

vi.mock("@/lib/sites", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sites")>()),
  checkOverlaps: vi.fn(),
  createSite: vi.fn(),
}));

import { checkOverlaps, createSite, type SiteOverlap } from "@/lib/sites";
import { pickOption } from "@/test/options";
import NewSitePage from "./page";

const OVERLAP: SiteOverlap = {
  id: "s-existing",
  name: "Northern fuel depot",
  kind: "depot",
  share_of_new_zone: 0.62,
  share_of_existing_zone: 0.35,
};

async function fillRequiredFields() {
  fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
    target: { value: "East storage pad" },
  });
  pickOption("Kind", "Depot");
  fireEvent.change(screen.getByLabelText("Captured"), { target: { value: "2026-05-20" } });
  fireEvent.change(screen.getByLabelText("Source 1 link 1"), {
    target: { value: "https://browser.dataspace.copernicus.eu/scene-9" },
  });
  fireEvent.click(await screen.findByRole("button", { name: "Draw closed" }));
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(checkOverlaps).mockResolvedValue([]);
  vi.mocked(createSite).mockResolvedValue({ id: "s-created" } as never);
});

describe("NewSitePage", () => {
  it("fetches overlaps in the background with no inline banner and confirms them on Publish site", async () => {
    vi.mocked(checkOverlaps).mockResolvedValue([OVERLAP]);
    render(<NewSitePage />);

    fireEvent.click(await screen.findByRole("button", { name: "Draw closed" }));
    await waitFor(() => expect(checkOverlaps).toHaveBeenCalledTimes(1));

    expect(screen.queryByText(/This contour overlaps/)).toBeNull();
    expect(
      screen.queryAllByRole("status").filter((el) => !el.className.includes("sr-only")),
    ).toEqual([]);

    // Validation still runs before the overlap confirmation dialog opens.
    fireEvent.click(screen.getByRole("button", { name: "Publish site" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(createSite).not.toHaveBeenCalled();

    fireEvent.change(screen.getByRole("textbox", { name: "Name" }), {
      target: { value: "East storage pad" },
    });
    pickOption("Kind", "Depot");
    fireEvent.change(screen.getByLabelText("Captured"), { target: { value: "2026-05-20" } });
    fireEvent.change(screen.getByLabelText("Source 1 link 1"), {
      target: { value: "https://browser.dataspace.copernicus.eu/scene-9" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Publish site" }));
    expect(createSite).not.toHaveBeenCalled();

    const dialog = screen.getByRole("dialog", { name: "This contour overlaps an existing site" });
    const link = within(dialog).getByRole("link", { name: "Northern fuel depot" });
    expect(link).toHaveAttribute("href", "/sites/s-existing");
    expect(link).toHaveAttribute("target", "_blank");
    expect(within(dialog).getByText("Depot")).toBeInTheDocument();
    expect(within(dialog).getByText(/62% of your contour, 35% of theirs/)).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(createSite).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Publish site" }));
    const reopen = screen.getByRole("dialog", { name: "This contour overlaps an existing site" });
    fireEvent.click(within(reopen).getByRole("button", { name: "Publish anyway" }));

    await waitFor(() => expect(createSite).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/sites/s-created"));
  });

  it("combines overlap and mismatched snapshot warnings in a single click-time dialog", async () => {
    vi.mocked(checkOverlaps).mockResolvedValue([OVERLAP]);
    render(<NewSitePage />);

    await fillRequiredFields();
    await waitFor(() => expect(checkOverlaps).toHaveBeenCalledTimes(1));

    fireEvent.click(
      screen.getByRole("button", { name: "Archive source 1, browser.dataspace.copernicus.eu" }),
    );
    fireEvent.change(
      screen.getByLabelText("Archived copy of source 1, browser.dataspace.copernicus.eu"),
      {
        target: {
          value: "https://web.archive.org/web/20260601120000/https://elsewhere.test/wrong",
        },
      },
    );
    expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish site" }));
    const dialog = screen.getByRole("dialog", { name: "This contour overlaps an existing site" });
    expect(within(dialog).getByRole("link", { name: "Northern fuel depot" })).toBeInTheDocument();
    expect(
      within(dialog).getByText("Archived snapshot looks like another link"),
    ).toBeInTheDocument();
    expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Publish anyway" }));
    await waitFor(() => expect(createSite).toHaveBeenCalledTimes(1));
  });

  it("confirms a standalone mismatched snapshot on Publish site with no inline warning", async () => {
    render(<NewSitePage />);

    await fillRequiredFields();
    fireEvent.click(
      screen.getByRole("button", { name: "Archive source 1, browser.dataspace.copernicus.eu" }),
    );
    fireEvent.change(
      screen.getByLabelText("Archived copy of source 1, browser.dataspace.copernicus.eu"),
      {
        target: {
          value: "https://web.archive.org/web/20260601120000/https://elsewhere.test/wrong",
        },
      },
    );
    expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Publish site" }));
    const dialog = screen.getByRole("dialog", { name: "Archived snapshot looks like another link" });
    expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole("button", { name: "Publish anyway" }));
    await waitFor(() => expect(createSite).toHaveBeenCalledTimes(1));
  });

  it("opens the interactive site walkthrough on first visit and steps through all four sections", () => {
    window.localStorage.clear();
    render(<NewSitePage />);

    expect(screen.getByRole("region", { name: "New site walkthrough" })).toBeInTheDocument();
    expect(screen.getByText("Step 1 of 4")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Step 2 of 4")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Step 3 of 4")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Step 4 of 4")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    expect(screen.queryByRole("region", { name: "New site walkthrough" })).toBeNull();
  });
});
