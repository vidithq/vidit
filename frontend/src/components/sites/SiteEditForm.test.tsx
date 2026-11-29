import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

// jsdom cannot mount the draw canvas (WebGL).
vi.mock("@/components/map/ZoneDrawMap", () => import("@/test/zoneDrawMapStub"));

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
  return screen.getByRole("button", { name: "Save version 4" });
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
    fireEvent.click(within(panel).getByRole("button", { name: "Save version 4" }));

    await waitFor(() => expect(push).toHaveBeenCalledWith("/sites/s1"));
    expect(saveSiteVersion).toHaveBeenCalledWith(
      "s1",
      expect.objectContaining({ version_no: 3, name: "Depot South", note: "Renamed after the fire" }),
    );
  });
});
