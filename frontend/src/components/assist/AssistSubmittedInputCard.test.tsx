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
});
