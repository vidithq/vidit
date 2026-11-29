import { render, screen, fireEvent } from "@testing-library/react";
import Image from "next/image";
import { afterEach, describe, expect, it, vi } from "vitest";

import { GraphicContentGate } from "./GraphicContentGate";

const REVEAL = "Show graphic content (18 or older)";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GraphicContentGate", () => {
  it("hides the media behind a confirmation until the reader answers", () => {
    render(
      <GraphicContentGate>
        <Image src="/media/a.jpg" alt="A street corner" width={100} height={100} />
      </GraphicContentGate>,
    );

    const covered = screen.getByAltText("A street corner").parentElement;
    // Inert and out of the accessibility tree.
    expect(covered).toHaveAttribute("aria-hidden", "true");
    // Tab and Enter must not reach the covered media.
    expect(covered).toHaveAttribute("inert");
    expect(screen.getByRole("button", { name: REVEAL })).toBeInTheDocument();
  });

  it("reveals every mounted instance from one confirmation", () => {
    render(
      <>
        <GraphicContentGate>
          <Image src="/media/a.jpg" alt="First" width={100} height={100} />
        </GraphicContentGate>
        <GraphicContentGate variant="compact">
          <Image src="/media/b.jpg" alt="Second" width={100} height={100} />
        </GraphicContentGate>
      </>,
    );

    // No `storage` event fires in the writing tab; the primitive keeps its own
    // subscribers.
    expect(screen.getAllByRole("button", { name: REVEAL })).toHaveLength(2);
    fireEvent.click(screen.getAllByRole("button", { name: REVEAL })[0]);

    expect(screen.queryByRole("button", { name: REVEAL })).toBeNull();
    expect(screen.getByAltText("First").closest("[inert]")).toBeNull();
    expect(screen.getByAltText("Second").closest("[inert]")).toBeNull();
  });

  it("starts revealed for an instance mounted after the confirmation", () => {
    render(
      <GraphicContentGate>
        <Image src="/media/a.jpg" alt="First" width={100} height={100} />
      </GraphicContentGate>,
    );
    fireEvent.click(screen.getByRole("button", { name: REVEAL }));

    render(
      <GraphicContentGate variant="compact">
        <Image src="/media/c.jpg" alt="Later" width={100} height={100} />
      </GraphicContentGate>,
    );

    expect(screen.queryByRole("button", { name: REVEAL })).toBeNull();
    expect(screen.getByAltText("Later").closest("[inert]")).toBeNull();
  });

  it("reveals in memory when sessionStorage.setItem throws QuotaExceededError", async () => {
    vi.resetModules();
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new DOMException("Quota exceeded", "QuotaExceededError");
    });
    const { GraphicContentGate: FreshGate } = await import("./GraphicContentGate");

    render(
      <FreshGate>
        <Image src="/media/a.jpg" alt="Blocked storage" width={100} height={100} />
      </FreshGate>,
    );

    fireEvent.click(screen.getByRole("button", { name: REVEAL }));

    expect(screen.queryByRole("button", { name: REVEAL })).toBeNull();
    expect(screen.getByAltText("Blocked storage").closest("[inert]")).toBeNull();
  });
});
