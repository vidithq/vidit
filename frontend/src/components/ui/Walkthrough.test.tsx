import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { useWalkthrough } from "@/hooks/useWalkthrough";
import { resetClientStores } from "@/lib/clientStorage";
import { WalkthroughCard, type WalkthroughStep } from "./Walkthrough";

type DemoTarget = "first" | "second";

const STEPS: readonly WalkthroughStep<DemoTarget>[] = [
  { target: "first", title: "First step", body: "Step one body." },
  { target: "second", title: "Second step", body: "Step two body." },
];
const TARGETS: readonly DemoTarget[] = ["first", "second"];

function WalkthroughHarness({ requested }: { requested: boolean }) {
  const tour = useWalkthrough({
    tourId: "submit",
    userId: "user-1",
    targets: TARGETS,
    autoOpen: false,
    requested,
  });

  return (
    <div>
      <input aria-label="Note" />
      {tour.activeStep !== null && (
        <WalkthroughCard
          steps={STEPS}
          step={tour.activeStep}
          label="Demo walkthrough"
          guideHref="/guide/submit"
          guideLabel="Read guide"
          onPrev={tour.prev}
          onNext={tour.next}
          onDismiss={tour.dismiss}
        />
      )}
    </div>
  );
}

describe("WalkthroughCard and useWalkthrough", () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetClientStores();
  });

  it("navigates with ArrowRight/ArrowLeft, dismisses with Escape, and ignores arrows inside inputs", () => {
    render(<WalkthroughHarness requested />);

    expect(screen.getByText("Step 1 of 2")).toBeInTheDocument();

    // Arrow keys inside an editable control must not step the walkthrough.
    const input = screen.getByLabelText("Note");
    input.focus();
    fireEvent.keyDown(input, { key: "ArrowRight" });
    expect(screen.getByText("Step 1 of 2")).toBeInTheDocument();

    // Outside editable controls, ArrowRight and ArrowLeft step cleanly.
    input.blur();
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(screen.getByText("Step 2 of 2")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(screen.getByText("Step 1 of 2")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("region", { name: "Demo walkthrough" })).toBeNull();
  });

  it("reopens on an already-mounted page when requested toggles back to true", () => {
    const { rerender } = render(<WalkthroughHarness requested />);
    expect(screen.getByText("Step 1 of 2")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Skip tour" }));
    expect(screen.queryByRole("region", { name: "Demo walkthrough" })).toBeNull();

    rerender(<WalkthroughHarness requested={false} />);
    rerender(<WalkthroughHarness requested />);
    expect(screen.getByText("Step 1 of 2")).toBeInTheDocument();
  });

  it("invokes onDismiss when Escape is pressed directly on WalkthroughCard", () => {
    const onDismiss = vi.fn();
    render(
      <WalkthroughCard
        steps={STEPS}
        step={0}
        label="Standalone"
        guideHref="/guide/submit"
        guideLabel="Read guide"
        onPrev={vi.fn()}
        onNext={vi.fn()}
        onDismiss={onDismiss}
      />,
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });
});
