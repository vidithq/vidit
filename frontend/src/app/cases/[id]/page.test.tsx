import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
  fetchCaseSequence,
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
    status: "draft",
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

  it("exports the case as OSA JSON or ZIP from the Share popover", async () => {
    vi.mocked(downloadCaseOsa).mockResolvedValue("case-c1.osa.json");
    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    fireEvent.click(screen.getByRole("button", { name: "Export OSA JSON" }));
    await waitFor(() => expect(downloadCaseOsa).toHaveBeenCalledWith("c1", "json"));

    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    fireEvent.click(screen.getByRole("button", { name: "Export OSA package" }));
    await waitFor(() => expect(downloadCaseOsa).toHaveBeenCalledWith("c1", "zip"));
  });

  it("shares the case link from the Share popover for a visitor", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    fireEvent.click(screen.getByRole("button", { name: "Copy link" }));

    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/cases/c1`),
    );
  });

  it("shares the case link from the Share popover for the owner too", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });

    await renderPage();

    fireEvent.click(screen.getByRole("button", { name: "Share" }));
    fireEvent.click(screen.getByRole("button", { name: "Copy link" }));

    await waitFor(() =>
      expect(writeText).toHaveBeenCalledWith(`${window.location.origin}/cases/c1`),
    );
  });

  it("hands a visitor Share then Report and no owner control", async () => {
    await renderPage();

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual(["Share", "Report"]);
    expect(screen.queryByRole("button", { name: "Delete this case" })).not.toBeInTheDocument();
    for (const name of ["Edit this case", "Your geolocations"]) {
      expect(screen.queryByRole("link", { name })).not.toBeInTheDocument();
    }
  });

  it("gives the owner Edit then Share, with Delete moved to the edit page", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));

    await renderPage();

    const actions = screen.getByRole("complementary", { name: "Actions" });
    expect(
      [...actions.querySelectorAll("a, button")].map((el) => el.getAttribute("aria-label")),
    ).toEqual(["Edit this case", "Share"]);
    expect(within(actions).getByRole("link", { name: "Edit this case" })).toHaveAttribute(
      "href",
      "/cases/c1/edit",
    );
    expect(screen.queryByRole("button", { name: "Delete this case" })).not.toBeInTheDocument();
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
    fireEvent.change(screen.getByLabelText("Details"), {
      target: { value: "This case republishes our copyrighted footage without permission." },
    });
    fireEvent.change(screen.getByLabelText("Full name or organization"), {
      target: { value: "Claire Martin" },
    });
    fireEvent.change(screen.getByLabelText("Email address"), {
      target: { value: "claire@example.org" },
    });
    fireEvent.click(screen.getByLabelText(/I confirm in good faith/i));
    fireEvent.click(screen.getByRole("button", { name: "Send report" }));

    await waitFor(() =>
      expect(reportContent).toHaveBeenCalledWith("case", "c1", {
        reason: "copyright",
        details: "This case republishes our copyrighted footage without permission.",
        good_faith_confirmed: true,
        anonymous_csam: false,
        reporter_name: "Claire Martin",
        reporter_email: "claire@example.org",
      }),
    );
    await waitFor(() =>
      expect(
        screen.getAllByRole("status").map((status) => status.textContent).join(" "),
      ).toContain("Report received"),
    );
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

  it("renders collected sources read-only as clickable links and hides the section when empty", async () => {
    useAuth.mockReturnValue(signedInAs("ana", { id: "u1" }));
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
    expect(screen.getByRole("link", { name: /Railway depot clip/ })).toHaveAttribute(
      "href",
      "/sources/cs1",
    );
    expect(screen.queryByRole("button", { name: "Add source" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Remove Railway depot clip/ })).toBeNull();
  });
});
