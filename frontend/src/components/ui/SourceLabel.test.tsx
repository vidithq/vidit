import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SourceLabel } from "./SourceLabel";

describe("SourceLabel", () => {
  it("strips www. and links valid http(s) URLs in link variant", () => {
    render(<SourceLabel url="https://www.t.me/channel/123" variant="link" />);
    const link = screen.getByRole("link", { name: "t.me" });
    expect(link).toHaveAttribute("href", "https://www.t.me/channel/123");
    expect(link).toHaveAttribute("title", "https://www.t.me/channel/123");
  });

  it("renders hostname as plain text in inline variant", () => {
    render(<SourceLabel url="https://x.com/user/status/1" variant="inline" />);
    expect(screen.getByText("x.com")).toBeInTheDocument();
    expect(screen.queryByRole("link")).toBeNull();
  });

  it.each([null, "", "not a url", "javascript:alert(1)", "ftp://example.com/file"])(
    "renders no source for %s instead of an orange link",
    (badUrl) => {
      render(<SourceLabel url={badUrl} variant="link" />);
      expect(screen.getByText("no source")).toBeInTheDocument();
      expect(screen.queryByRole("link")).toBeNull();
    },
  );
});
