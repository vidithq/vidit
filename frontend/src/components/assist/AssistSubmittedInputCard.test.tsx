import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { AssistRunRead } from "@/lib/assist";
import { AssistRunSourceCard } from "./AssistSubmittedInputCard";

function run(sourceMedia: AssistRunRead["source_media"]): AssistRunRead {
  return {
    id: "run-1",
    source_kind: "upload",
    source_url: "https://example.org/post/1",
    source_media: sourceMedia,
  } as AssistRunRead;
}

describe("AssistRunSourceCard", () => {
  it("shows one tile per submitted media and opens an image in the viewer", () => {
    render(
      <AssistRunSourceCard
        run={run([
          { url: "https://media.example/clip.mp4", kind: "video" },
          { url: "https://media.example/street.jpg", kind: "image" },
          { url: "https://media.example/roof.jpg", kind: "image" },
        ])}
      />,
    );

    expect(screen.getByRole("img", { name: "Source media 2" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "View source media 3" }));
    expect(screen.getByRole("dialog", { name: "Source media" })).toBeInTheDocument();
  });

  it("lists the selected clips, and nothing when the run uses the full video", () => {
    const video = run([{ url: "https://media.example/clip.mp4", kind: "video" }]);
    const { rerender } = render(
      <AssistRunSourceCard
        run={{
          ...video,
          clip_ranges: [
            { start_s: 0, end_s: 3.2 },
            { start_s: 66, end_s: 69.5 },
          ],
        }}
      />,
    );
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual([
      "0:00.0 -> 0:03.2",
      "1:06.0 -> 1:09.5",
    ]);

    rerender(<AssistRunSourceCard run={{ ...video, clip_ranges: null }} />);
    expect(screen.queryByText("Clips")).not.toBeInTheDocument();
  });
});
