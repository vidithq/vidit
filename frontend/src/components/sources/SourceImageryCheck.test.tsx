import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { newSourceDraft, type SourceCheck, type SourceDraft } from "@/lib/sources";

import { SourceImageryCheck } from "./SourceImageryCheck";

import { apiFetch } from "@/test/apiStub";
vi.mock("@/lib/api", () => import("@/test/apiStub"));

const EARTH = "https://earth.google.com/web/@47.09,37.54,50a";
const MAPS = "https://www.google.com/maps/@47.09,37.54,500m";

const CHECK: SourceCheck = {
  links: [
    {
      url: EARTH,
      provider: {
        id: "google_earth",
        name: "Google Earth web",
        group: "accepted",
        credit: "Google and every provider listed in Data attribution",
        help: "Turn on historical imagery, step to the capture day and copy the link.",
      },
    },
    {
      url: MAPS,
      provider: {
        id: "google_maps",
        name: "Google Maps",
        group: "not_reopenable",
        credit: "",
        help: "Google Maps shows no capture date.",
      },
    },
  ],
  warnings: [
    { code: "permalink_shape", message: "The link carries no imagery date.", url: EARTH },
    { code: "provider_not_reopenable", message: "Google Maps shows no capture date.", url: MAPS },
    { code: "capture_date_missing", message: "Give the capture date.", url: null },
  ],
};

const draft = (overrides: Partial<SourceDraft>): SourceDraft => ({
  ...newSourceDraft(),
  links: [EARTH, MAPS].map((url) => ({ url, postedAt: "", snapshotUrl: "", stored: null })),
  ...overrides,
});

async function settle() {
  await act(async () => {
    vi.advanceTimersByTime(500);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  apiFetch.mockResolvedValue(CHECK);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("SourceImageryCheck", () => {
  it("checks a satellite source and shows each provider's help and credit", async () => {
    render(<SourceImageryCheck draft={draft({ captureDevice: "satellite" })} />);
    await settle();
    const [path, init] = apiFetch.mock.calls[0];
    expect(path).toBe("/sources/check");
    expect(JSON.parse(init.body)).toEqual({
      capture_device: "satellite",
      captured_at: null,
      links: [
        { url: EARTH, snapshot_url: null },
        { url: MAPS, snapshot_url: null },
      ],
    });
    expect(screen.getByText("Google Earth web")).toBeInTheDocument();
    expect(screen.getByText(CHECK.links[0].provider!.help)).toBeInTheDocument();
    expect(
      screen.getByText("Credit: Google and every provider listed in Data attribution")
    ).toBeInTheDocument();
    expect(screen.getByText("Google Maps")).toBeInTheDocument();
    expect(screen.getByText(CHECK.links[1].provider!.help)).toBeInTheDocument();
    expect(screen.queryByText(/^Credit: $/)).toBeNull();
  });

  it("shows no warning", async () => {
    render(<SourceImageryCheck draft={draft({ captureDevice: "aircraft" })} />);
    await settle();
    expect(screen.queryByText("The link carries no imagery date.")).toBeNull();
    expect(screen.queryByText("Give the capture date.")).toBeNull();
  });

  it("runs no check for another capture device", async () => {
    const { container } = render(
      <SourceImageryCheck draft={draft({ captureDevice: "drone" })} />
    );
    await settle();
    expect(apiFetch).not.toHaveBeenCalled();
    expect(container).toBeEmptyDOMElement();
  });

  it("shows nothing when the check fails", async () => {
    apiFetch.mockRejectedValue(new Error("down"));
    const { container } = render(<SourceImageryCheck draft={draft({ captureDevice: "satellite" })} />);
    await settle();
    expect(container.textContent).toBe("");
  });
});
