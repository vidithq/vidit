import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useAuth } from "@/test/authStub";
import { navState, push } from "@/test/navigationStub";

vi.mock("next/navigation", () => import("@/test/navigationStub"));

// MapLibre touches `window` at module scope; the stub reports the pins, which is lit, and offers a pin click.
vi.mock("next/dynamic", () => ({
  default: () =>
    function MapStub({
      points,
      selectedId,
      onPointClick,
    }: {
      points: unknown[];
      selectedId?: string | null;
      onPointClick?: (id: string) => void;
    }) {
      return (
        <div
          data-testid="map"
          data-points={points.length}
          data-selected={selectedId ?? ""}
        >
          <button type="button" onClick={() => onPointClick?.("e2")}>
            pin e2
          </button>
        </div>
      );
    },
}));

vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));

import { useApiResource } from "@/test/apiResourceStub";
vi.mock("@/hooks/useApiResource", () => import("@/test/apiResourceStub"));
const actualApiResource = await vi.importActual<typeof import("@/hooks/useApiResource")>(
  "@/hooks/useApiResource",
);

// The page walks the cursor once and hands that sequence to the map and the list.
vi.mock("@/lib/cases", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/cases")>()),
  fetchCaseSequence: vi.fn(),
  deleteCase: vi.fn(),
  addCaseSource: vi.fn(),
  removeCaseSource: vi.fn(),
}));
vi.mock("@/lib/reports", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/reports")>()),
  reportContent: vi.fn(),
}));
vi.mock("@/lib/osa", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/osa")>()),
  downloadCaseOsa: vi.fn(),
}));

import {
  addCaseSource,
  deleteCase,
  fetchCaseSequence,
  removeCaseSource,
  type CaseDetail,
} from "@/lib/cases";
import { downloadCaseOsa } from "@/lib/osa";
import { reportContent } from "@/lib/reports";

import CasePage from "./page";
import { signedInAs, signedOut } from "@/test/auth";
import { caseRow, eventRow } from "@/test/case";
import { source } from "@/test/eventDetail";
import { pickOption } from "@/test/options";

const ITEMS = [
  eventRow("e1", "Strike on the rail junction"),
  eventRow("e2", "Damaged locomotive shed", {
    status: "detected",
    occurred_date: "2026-03-15",
    coords: { lat: 49.613, lng: 37.492 },
  }),
];

/** The one path the page reads: the case (while custom loader calls like useCaseSequence run real). */
function mockReads(data: CaseDetail, refetch = vi.fn()) {
  useApiResource.mockImplementation((path: string | null, loader?: never, fallback?: string) => {
    if (loader) return actualApiResource.useApiResource(path, loader, fallback);
    return { data, error: null, loading: false, refetch };
  });
}

/** Render, then wait for the sequence walk: the map and the list draw from it. */
async function renderPage() {
  render(<CasePage />);
  await screen.findByRole("heading", { name: "Kupiansk rail corridor" });
  await waitFor(() => expect(fetchCaseSequence).toHaveBeenCalled());
}

beforeEach(() => {
  navState.params = { id: "c1" };
  navState.pathname = "/cases/c1";
  useAuth.mockReturnValue(signedOut());
  mockReads(caseRow());
  vi.mocked(fetchCaseSequence).mockResolvedValue(ITEMS);
});

describe("CasePage", () => {
  it("titles itself with the case and names its owner", async () => {
    await renderPage();

    expect(screen.getByRole("link", { name: "ana" })).toHaveAttribute(
      "href",
      "/profile/ana",
    );
    expect(screen.getByText("Case")).toBeInTheDocument();
  });

  it("says a withheld case is withheld, which only an admin reads", async () => {
    mockReads(caseRow({ hidden_at: "2026-10-28T09:30:00Z" }));
    await renderPage();

    expect(
      screen.getByText(
        "Withheld since 28 Oct 2026, 09:30 UTC. Only admins read this case until it is restored.",
      ),
    ).toBeInTheDocument();
  });

  it("shows no withheld banner on a live case", async () => {
    await renderPage();
    expect(screen.queryByText(/Withheld since/)).toBeNull();
  });

  it("prints the description whole, through the proof renderer", async () => {
    mockReads(
      caseRow({
        description: "<p>Three days of <strong>strikes</strong>.</p><ul><li><p>The eastern approach.</p></li></ul>",
      }),
    );

    await renderPage();

    expect(screen.getByText("Description")).toBeInTheDocument();
    // Written in the rich-text editor, so marks and the list are painted, not flattened.
    expect(screen.getByText("strikes").tagName).toBe("STRONG");
    expect(
      screen.getByText("The eastern approach.").closest("li"),
    ).not.toBeNull();
  });

  it("counts the items and names the span they cover", async () => {
    await renderPage();

    expect(screen.getByText("5 events")).toBeInTheDocument();
    expect(screen.getByText("14 Mar 2026 to 16 Mar 2026")).toBeInTheDocument();
  });

  it("shows the tags the case's items carry in Details", async () => {
    // Derived server-side from the items.
    mockReads(
      caseRow({
        tags: [
          { id: "t1", name: "satellite" },
          { id: "t2", name: "rail" },
        ],
      }),
    );

    await renderPage();

    expect(screen.getByText("satellite")).toBeInTheDocument();
    expect(screen.getByText("rail")).toBeInTheDocument();
  });

  it("maps the items' pins and lists them as direct event links under Events (N)", async () => {
    await renderPage();

    const map = await screen.findByTestId("map");
    expect(map).toHaveAttribute("data-points", "2");
    expect(map).toHaveAttribute("data-selected", "");
    expect(screen.getByRole("heading", { name: "Events (2)" })).toBeInTheDocument();
    expect(screen.queryByText(/Ordered by event date/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Previous" })).not.toBeInTheDocument();

    const rows = screen.getAllByRole("heading", { level: 3 });
    expect(rows.map((row) => row.textContent)).toEqual([
      "Strike on the rail junction",
      "Damaged locomotive shed",
    ]);
    expect(screen.getByRole("link", { name: "Strike on the rail junction" })).toHaveAttribute(
      "href",
      "/events/e1",
    );
    expect(screen.getByRole("link", { name: "Damaged locomotive shed" })).toHaveAttribute(
      "href",
      "/events/e2",
    );
  });

  it("lights an event pin on hover or focus, and navigates on pin click", async () => {
    await renderPage();

    const map = await screen.findByTestId("map");
    const firstLink = screen.getByRole("link", { name: "Strike on the rail junction" });

    fireEvent.mouseEnter(firstLink);
    expect(map).toHaveAttribute("data-selected", "e1");
    fireEvent.mouseLeave(firstLink);
    expect(map).toHaveAttribute("data-selected", "");

    fireEvent.focus(firstLink);
    expect(map).toHaveAttribute("data-selected", "e1");
    fireEvent.blur(firstLink);
    expect(map).toHaveAttribute("data-selected", "");

    fireEvent.click(screen.getByRole("button", { name: "pin e2" }));
    expect(push).toHaveBeenCalledWith("/events/e2");
  });

  it("offers no map for a case with nothing on it", async () => {
    mockReads(caseRow({ event_count: 0, first_date: null, last_date: null }));
    vi.mocked(fetchCaseSequence).mockResolvedValue([]);

    await renderPage();

    await waitFor(() =>
      expect(screen.getByText("No events in this case yet.")).toBeInTheDocument(),
    );
    expect(screen.queryByTestId("map")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Coverage" })).not.toBeInTheDocument();
  });

  it("exports the case as OSA JSON or ZIP from the header", async () => {
    vi.mocked(downloadCaseOsa).mockResolvedValue("case-c1.osa.json");
    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByRole("button", { name: "OSA JSON (.osa.json)" }));
    await waitFor(() => expect(downloadCaseOsa).toHaveBeenCalledWith("c1", "json"));

    fireEvent.click(screen.getByRole("button", { name: "Export" }));
    fireEvent.click(screen.getByRole("button", { name: "OSA package (.osa.zip)" }));
    await waitFor(() => expect(downloadCaseOsa).toHaveBeenCalledWith("c1", "zip"));
  });

  it("shares the case link for a visitor", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    Object.defineProperty(navigator, "share", { value: undefined, configurable: true });

    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Share" }));

    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/cases/c1`),
    );
  });

  it("shares the case link for the owner too", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    Object.defineProperty(navigator, "share", { value: undefined, configurable: true });

    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Share" }));

    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/cases/c1`),
    );
  });

  it("hands a visitor the report flag and no owner control", async () => {
    await renderPage();

    // Reporting works signed out.
    expect(screen.getByRole("button", { name: "Report" })).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Drop this case" }),
    ).not.toBeInTheDocument();
    for (const name of ["Edit this case", "Your geolocations"]) {
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
  });

  it("gives the owner Edit and Drop, with no extra catalogue button or per-item control", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));

    await renderPage();

    // Details and picker live on the edit page; the header has the two acts and no per-row control.
    expect(
      screen.getByRole("link", { name: "Edit this case" }),
    ).toHaveAttribute("href", "/cases/c1/edit");
    expect(
      screen.getByRole("button", { name: "Drop this case" }),
    ).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Your geolocations" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Remove Strike on the rail junction" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Title")).not.toBeInTheDocument();
  });

  it("reports the case from the header, with no account", async () => {
    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Report" }));
    // The panel names its subject so the flag is not mistaken for a report on an event.
    expect(screen.getByText("Report this case")).toBeInTheDocument();
    pickOption("Reason", "Copyright");
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));

    await waitFor(() =>
      expect(reportContent).toHaveBeenCalledWith("case", "c1", {
        reason: "copyright",
        details: null,
      }),
    );
    await waitFor(() =>
      expect(
        screen.getAllByRole("status").map((status) => status.textContent).join(" "),
      ).toContain("Report received"),
    );
  });

  it("drops the case on a second click, then lands on the profile", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
    vi.mocked(deleteCase).mockResolvedValue(undefined);

    await renderPage();

    // One click arms; nothing is written.
    fireEvent.click(screen.getByRole("button", { name: "Drop this case" }));
    expect(deleteCase).not.toHaveBeenCalled();

    const armed = screen.getByRole("button", {
      name: "Confirm drop this case",
    });
    fireEvent.click(armed);

    await waitFor(() => expect(deleteCase).toHaveBeenCalledWith("c1"));
    // The owner lands where their other cases are.
    await waitFor(() => expect(push).toHaveBeenCalledWith("/profile/ana"));
  });

  it("keeps the case and says so when the drop fails", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
    vi.mocked(deleteCase).mockRejectedValue(new Error("nope"));

    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Drop this case" }));
    fireEvent.click(
      screen.getByRole("button", { name: "Confirm drop this case" }),
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("nope");
    expect(push).not.toHaveBeenCalled();
  });

  describe("a long case", () => {
    const many = Array.from({ length: 45 }, (_, i) => ({
      ...ITEMS[0],
      id: `e${i + 1}`,
      title: `Strike ${i + 1}`,
    }));
    const rows = () => screen.getAllByRole("link", { name: /^Strike \d+$/ });

    it("lists the events 20 at a time behind Show more", async () => {
      vi.mocked(fetchCaseSequence).mockResolvedValue(many);

      await renderPage();

      await waitFor(() => expect(rows()).toHaveLength(20));
      fireEvent.click(screen.getByRole("button", { name: "Show more" }));
      expect(rows()).toHaveLength(40);
      fireEvent.click(screen.getByRole("button", { name: "Show more" }));
      expect(rows()).toHaveLength(45);
      expect(screen.queryByRole("button", { name: "Show more" })).not.toBeInTheDocument();
    });
  });

  it("displays collected sources when populated", async () => {
    mockReads({
      ...caseRow(),
      sources: [
        source({
          id: "cs1",
          title: "Railway depot clip",
          role: null,
          capture_device: "smartphone",
          links: [
            {
              url: "https://t.me/channel/99",
              posted_at: null,
              posted_at_precision: "instant",
              archived: null,
            },
          ],
        }),
      ],
    });
    await renderPage();

    expect(screen.getByText("Sources (1)")).toBeInTheDocument();
    expect(screen.getByText("Railway depot clip")).toBeInTheDocument();
  });

  it("lets the owner add and remove a collected source", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
    const refetch = vi.fn();
    mockReads(
      {
        ...caseRow(),
        sources: [source({ id: "cs1", title: "Depot photo", role: null })],
      },
      refetch,
    );
    vi.mocked(addCaseSource).mockResolvedValue(source({ id: "cs2", title: "New clip", role: null }));
    vi.mocked(removeCaseSource).mockResolvedValue(undefined);

    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Add source" }));
    fireEvent.change(screen.getByLabelText("Source URL"), {
      target: { value: "https://t.me/channel/555" },
    });
    fireEvent.change(screen.getByLabelText("Source title"), {
      target: { value: "New clip" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add source" }));

    await waitFor(() =>
      expect(addCaseSource).toHaveBeenCalledWith("c1", {
        source: {
          title: "New clip",
          capture_device: null,
          is_graphic: false,
          links: [
            {
              url: "https://t.me/channel/555",
              posted_at: null,
              posted_at_precision: "instant",
              snapshot_url: null,
            },
          ],
          tag_ids: [],
        },
      }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Remove Depot photo" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm remove Depot photo" }));
    await waitFor(() => expect(removeCaseSource).toHaveBeenCalledWith("c1", "cs1"));
  });
});
