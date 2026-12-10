import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/map/SiteMap", () => ({ default: () => <div data-testid="site-map" /> }));

import { push } from "@/test/navigationStub";
vi.mock("next/navigation", () => ({
  ...vi.importActual("next/navigation"),
  useRouter: () => ({ push, replace: vi.fn(), back: vi.fn() }),
  useParams: () => ({ id: "s1" }),
}));
vi.mock("@/hooks/useRequireAuth", () => import("@/test/requireAuthStub"));

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));

vi.mock("@/lib/sites", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/sites")>()),
  fileSiteSource: vi.fn(),
}));

import { fileSiteSource } from "@/lib/sites";
import { siteRow } from "@/test/site";
import FileSiteSourcePage from "./page";

const SITE = siteRow({ id: "s1", name: "Depot North" });

beforeEach(() => {
  vi.clearAllMocks();
  useApiResource.mockReturnValue({ data: SITE, error: null, refetch: vi.fn() });
  vi.mocked(fileSiteSource).mockResolvedValue({ id: "src-new" } as never);
});

describe("FileSiteSourcePage", () => {
  it("confirms a mismatched archived snapshot on File the source with no inline banner", async () => {
    render(<FileSiteSourcePage />);

    fireEvent.change(screen.getByLabelText("Captured"), { target: { value: "2026-05-20" } });
    fireEvent.change(screen.getByLabelText("Source 2 link 1"), {
      target: { value: "https://browser.dataspace.copernicus.eu/scene-2" },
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
    expect(screen.queryByText(/looks like a copy of/i)).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "File the source" }));
    const dialog = screen.getByRole("dialog", { name: "Archived snapshot looks like another link" });
    expect(within(dialog).getByText("https://elsewhere.test/wrong")).toBeInTheDocument();
    expect(fileSiteSource).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "File the source" }));
    const reopen = screen.getByRole("dialog", { name: "Archived snapshot looks like another link" });
    fireEvent.click(within(reopen).getByRole("button", { name: "File anyway" }));

    await waitFor(() => expect(fileSiteSource).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/sites/s1"));
  });
});
