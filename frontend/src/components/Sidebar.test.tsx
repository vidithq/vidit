import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { userRow } from "@/test/auth";
import { authState } from "@/test/authStub";
import { navState } from "@/test/navigationStub";
import Sidebar from "./Sidebar";

const viewer = vi.hoisted(() => ({
  drafts: 0,
  unread: 0,
  assistEnabled: false,
}));
vi.mock("@/contexts/AuthContext", () => import("@/test/authStub"));
vi.mock("@/contexts/AssistConfigContext", () => ({
  useAssistConfig: () => ({
    config: viewer.assistEnabled ? { enabled: true, modes: ["geolocate", "prove"], quota: null } : null,
    enabled: viewer.assistEnabled,
    loading: false,
    refresh: () => {},
  }),
}));
vi.mock("@/contexts/DraftsContext", () => ({
  useDraftsCount: () => ({ count: viewer.drafts, refresh: () => {} }),
}));
vi.mock("@/contexts/NotificationsContext", () => ({
  useUnreadNotifications: () => ({ unread: viewer.unread, refresh: () => {} }),
}));
vi.mock("next/navigation", () => import("@/test/navigationStub"));

beforeEach(() => {
  authState.user = userRow({ username: "analyst" });
  viewer.drafts = 0;
  viewer.unread = 0;
  viewer.assistEnabled = false;
  navState.pathname = "/map";
});

describe("Sidebar identity row", () => {
  // Collapsed by default: the handle lives in the row's `title`, which these queries key off.
  it("shows the analyst's own picture, and keeps the row named by the handle", () => {
    authState.user = userRow({ username: "analyst", avatar_url: "https://cdn.example.com/analyst.jpg" });
    const { container } = render(<Sidebar />);

    const picture = container.querySelector("img");
    expect(picture).toHaveAttribute("src", "https://cdn.example.com/analyst.jpg");
    // Decorative: an alt string would become the link's name and displace the handle.
    expect(picture).toHaveAttribute("alt", "");
    expect(screen.getByTitle("analyst")).toHaveAttribute(
      "href",
      "/profile/analyst",
    );
  });

  it("falls back to the icon circle when no picture is set", () => {
    const { container } = render(<Sidebar />);

    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByTitle("analyst").querySelector("svg")).not.toBeNull();
  });

  it("counts the drafts to review on the identity row", () => {
    authState.user = userRow({ username: "analyst", avatar_url: "https://cdn.example.com/analyst.jpg" });
    viewer.drafts = 3;
    render(<Sidebar />);

    expect(screen.getByTitle("analyst · 3 drafts to review")).toHaveTextContent("3 drafts to review");
  });
});

describe("Sidebar notifications row", () => {

  it("links the feed with no dot while nothing is unread", () => {
    render(<Sidebar />);

    const row = screen.getByRole("link", { name: "Notifications" });
    expect(row).toHaveAttribute("href", "/notifications");
    expect(row.querySelector(".bg-orange-500")).toBeNull();
  });

  it("shows the notify dot and names the count when something is unread", () => {
    viewer.unread = 2;
    render(<Sidebar />);

    const row = screen.getByTitle("Notifications");
    expect(row.querySelector(".bg-orange-500")).not.toBeNull();
    expect(row).toHaveTextContent("2 unread notifications");
  });

  it("names one unread notification in the singular", () => {
    viewer.unread = 1;
    render(<Sidebar />);
    expect(screen.getByTitle("Notifications")).toHaveTextContent("1 unread notification");
    expect(screen.getByTitle("Notifications")).not.toHaveTextContent("notifications");
  });
});

// Below `sm` the rail is a drawer behind a floating chip. jsdom applies no media query, so both
// halves of every `max-sm:` / `sm:` pair are in the DOM: these tests assert wiring, not which
// half a phone paints.
describe("Sidebar drawer controls", () => {

  it("opens the drawer from the chip and reports it on the button", () => {
    render(<Sidebar />);

    const open = screen.getByLabelText("Open navigation");
    expect(open).toHaveAttribute("aria-expanded", "false");
    expect(open).toHaveAttribute("aria-controls", "primary-navigation");
    // The button names the aside it drives, so the two must meet.
    expect(screen.getByLabelText("Primary navigation")).toHaveAttribute(
      "id",
      "primary-navigation",
    );

    fireEvent.click(open);

    expect(open).toHaveAttribute("aria-expanded", "true");

    // Map is the pinned pathname's row: this tap changes no route, so the pathname effect never runs
    // and the drawer would stay open.
    fireEvent.click(screen.getByRole("link", { name: "Map" }));

    expect(open).toHaveAttribute("aria-expanded", "false");
  });

  it("closes the drawer when the scrim is tapped", () => {
    render(<Sidebar />);

    const open = screen.getByLabelText("Open navigation");
    // The scrim carries its own name, distinct from the foot row's "Close navigation"; it exists only
    // while the drawer is open.
    expect(screen.queryByLabelText("Close navigation overlay")).toBeNull();

    fireEvent.click(open);
    const scrim = screen.getByLabelText("Close navigation overlay");
    fireEvent.click(scrim);

    expect(open).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByLabelText("Close navigation overlay")).toBeNull();
    // The foot row keeps its own name throughout, so the two controls never merge in a reader's list.
    expect(screen.getAllByLabelText("Close navigation")).toHaveLength(1);
  });

  it("closes the drawer when the viewport crosses `sm`", () => {
    // The drawer is state, not a class, so a widening viewport can't clear it. jsdom answers no media
    // query: this test stands the listener up (the setup stub registers nothing).
    const listeners: ((event: MediaQueryListEvent) => void)[] = [];
    const original = window.matchMedia;
    window.matchMedia = ((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener(_type: string, listener: (e: MediaQueryListEvent) => void) {
        listeners.push(listener);
      },
      removeEventListener(
        _type: string,
        listener: (e: MediaQueryListEvent) => void,
      ) {
        const i = listeners.indexOf(listener);
        if (i >= 0) listeners.splice(i, 1);
      },
      dispatchEvent: () => false,
    })) as typeof window.matchMedia;

    try {
      render(<Sidebar />);
      const open = screen.getByLabelText("Open navigation");
      fireEvent.click(open);
      expect(open).toHaveAttribute("aria-expanded", "true");

      expect(listeners).toHaveLength(1);
      act(() => {
        for (const listener of listeners) {
          listener({ matches: true } as MediaQueryListEvent);
        }
      });

      expect(open).toHaveAttribute("aria-expanded", "false");
    } finally {
      window.matchMedia = original;
    }
  });

  it("moves focus into the drawer and hands it back on close", () => {
    render(<Sidebar />);

    const open = screen.getByLabelText("Open navigation");
    const aside = screen.getByLabelText("Primary navigation");

    fireEvent.click(open);
    // The first nav row, so a reader lands on the destinations, not on what sat behind the scrim.
    expect(aside.contains(document.activeElement)).toBe(true);
    expect(aside).toHaveAttribute("role", "dialog");
    expect(aside).toHaveAttribute("aria-modal", "true");

    fireEvent.click(screen.getByLabelText("Close navigation overlay"));

    expect(document.activeElement).toBe(open);
    expect(aside).not.toHaveAttribute("role");
    expect(aside).not.toHaveAttribute("aria-modal");
  });

  it("closes the drawer on a route change it did not start", () => {
    const { rerender } = render(<Sidebar />);

    const open = screen.getByLabelText("Open navigation");
    fireEvent.click(open);
    expect(open).toHaveAttribute("aria-expanded", "true");

    // Ways out that aren't a tap on a drawer row: a redirect, the back button.
    navState.pathname = "/about";
    rerender(<Sidebar />);

    expect(open).toHaveAttribute("aria-expanded", "false");
  });

  it("leaves the pinned rail expanded when a link is clicked", () => {
    render(<Sidebar />);

    const toggle = screen.getByLabelText("Expand sidebar");
    fireEvent.click(toggle);

    // The rail renders labels a transition later, so the row is named by its `title` here; either way
    // the name is "Map".
    fireEvent.click(screen.getByRole("link", { name: "Map" }));

    expect(screen.getByLabelText("Collapse sidebar")).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("links the feed and lights it on its page", () => {
    navState.pathname = "/feed";
    render(<Sidebar />);

    const entry = screen.getByRole("link", { name: "Feed" });
    expect(entry).toHaveAttribute("href", "/feed");
    expect(entry).not.toHaveClass("text-neutral-400");
    expect(screen.getByRole("link", { name: "Map" })).toHaveClass(
      "text-neutral-400",
    );
  });
});

describe("Sidebar signed-out rail", () => {
  beforeEach(() => {
    authState.user = null;
    navState.pathname = "/map";
  });

  it("hides the entries that need a session and keeps the public ones", () => {
    render(<Sidebar />);

    for (const name of ["Submit", "Feed", "Guides"]) {
      expect(screen.queryByRole("link", { name })).toBeNull();
    }
    for (const name of ["Map", "Search", "About", "Sign in"]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
  });

  it.each(["/guide", "/guide/submit", "/methodology", "/import", "/bot"])(
    "highlights Guides once signed in and leaves About inactive on %s",
    (pathname) => {
      authState.user = userRow({ username: "analyst" });
      navState.pathname = pathname;
      render(<Sidebar />);

      const guides = screen.getByRole("link", { name: "Guides" });
      expect(guides).toHaveAttribute("href", "/guide");
      expect(guides).not.toHaveClass("text-neutral-400");
      expect(screen.getByRole("link", { name: "About" })).toHaveClass("text-neutral-400");
    },
  );

  it("hides Assist when disabled once signed in", () => {
    authState.user = userRow({ username: "analyst" });
    render(<Sidebar />);

    expect(screen.getByRole("link", { name: "Submit" })).toHaveAttribute("href", "/submit");
    expect(screen.queryByRole("link", { name: "Requests" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Assist" })).toBeNull();
  });

  it("shows Assist when enabled and highlights on /assist routes", () => {
    authState.user = userRow({ username: "analyst" });
    viewer.assistEnabled = true;
    navState.pathname = "/assist/550e8400-e29b-41d4-a716-446655440000";
    render(<Sidebar />);

    const assist = screen.getByRole("link", { name: "Assist" });
    expect(assist).toHaveAttribute("href", "/assist");
    expect(assist).not.toHaveClass("text-neutral-400");
  });
});

describe("Sidebar community links", () => {

  it("links the GitHub, X and Discord pages", () => {
    render(<Sidebar />);
    fireEvent.click(screen.getByLabelText("Open navigation"));

    for (const name of ["Vidit on GitHub", "Vidit on X", "Vidit Discord"]) {
      expect(screen.getByRole("link", { name })).toBeInTheDocument();
    }
  });
});
