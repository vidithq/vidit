import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { renderProof } from "./ProofBody";

function renderHtml(html: string | null, gateImages?: boolean) {
  return render(<div>{renderProof(html, { gateImages })}</div>).container;
}

describe("renderProof", () => {
  it("renders nothing for a missing or empty body", () => {
    expect(renderProof(null)).toBeNull();
    expect(renderProof("")).toBeNull();
  });

  it("renders paragraphs with their marks", () => {
    const container = renderHtml(
      "<p><strong>bold</strong><em>italic</em><s>struck</s><code>mono</code></p>",
    );
    expect(container.querySelector("p strong")).toHaveTextContent("bold");
    expect(container.querySelector("em")).toHaveTextContent("italic");
    expect(container.querySelector("s")).toHaveTextContent("struck");
    expect(container.querySelector("code")).toHaveTextContent("mono");
  });

  it("opens a safe link in a new tab with the user-content rel", () => {
    const container = renderHtml('<p><a href="https://example.com/post">source</a></p>');
    const a = container.querySelector("a");
    expect(a).toHaveAttribute("href", "https://example.com/post");
    expect(a).toHaveAttribute("target", "_blank");
    expect(a).toHaveAttribute("rel", "noopener noreferrer nofollow ugc");
  });

  it("asks before a link to an unknown host leaves, showing the full URL", () => {
    renderHtml('<p><a href="https://example.com/post?id=7">source</a></p>');
    fireEvent.click(screen.getByRole("link", { name: "source" }));
    expect(screen.getByRole("dialog", { name: "Leave Vidit?" })).toHaveTextContent(
      "https://example.com/post?id=7",
    );
  });

  it("opens a link to a known host in one click", () => {
    renderHtml('<p><a href="https://web.archive.org/web/2026/https://t.me/c/1">copy</a></p>');
    const a = screen.getByRole("link", { name: "copy" });
    expect(a).not.toHaveAttribute("aria-haspopup");
    fireEvent.click(a);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("keeps a link to Vidit itself in the app", () => {
    renderHtml('<p><a href="https://vidit.app/events/42#map">event</a></p>');
    const a = screen.getByRole("link", { name: "event" });
    expect(a).toHaveAttribute("href", "/events/42#map");
    expect(a).not.toHaveAttribute("target");
  });

  it("drops the attributes a stored link carries besides href", () => {
    const container = renderHtml(
      '<p><a href="https://example.com/" target="_self" onclick="alert(1)" class="x">s</a></p>',
    );
    const a = container.querySelector("a")!;
    expect(a).toHaveAttribute("target", "_blank");
    expect(a).not.toHaveAttribute("onclick");
    expect(a).not.toHaveClass("x");
  });

  it.each([
    ["no href", "<a>orphan</a>"],
    ["a javascript: href", '<a href="javascript:alert(1)">orphan</a>'],
    ["a relative href", '<a href="/x">orphan</a>'],
  ])("renders the text of a link with %s, without the anchor", (_, link) => {
    const container = renderHtml(`<p>${link}</p>`);
    expect(container.querySelector("a")).toBeNull();
    expect(container).toHaveTextContent("orphan");
  });

  it("renders h2 and h3, and only the text of other headings", () => {
    const container = renderHtml("<h1>one</h1><h2>two</h2><h3>three</h3><h4>four</h4>");
    expect(container.querySelector("h2")).toHaveTextContent("two");
    expect(container.querySelector("h3")).toHaveTextContent("three");
    expect(container.querySelector("h1, h4")).toBeNull();
    expect(container).toHaveTextContent("one");
    expect(container).toHaveTextContent("four");
  });

  it("renders lists, quotes, code blocks, rules and line breaks", () => {
    const container = renderHtml(
      "<ul><li><p>li</p></li></ul><ol><li>first</li></ol><blockquote>quoted</blockquote>" +
        "<pre><code>const a = 1;\nb</code></pre><hr><p>line<br>break</p>",
    );
    expect(container.querySelector("ul li")).toHaveTextContent("li");
    expect(container.querySelector("ol li")).toHaveTextContent("first");
    expect(container.querySelector("blockquote")).toHaveTextContent("quoted");
    expect(container.querySelector("pre code")).toHaveTextContent("const a = 1;");
    expect(container.querySelector("hr")).not.toBeNull();
    expect(container.querySelector("p br")).not.toBeNull();
  });

  it("drops a script with its text", () => {
    const container = renderHtml("<p>safe</p><script>alert(1)</script>");
    expect(container.firstElementChild!.textContent).toBe("safe");
  });

  it("renders only the text of a tag outside the allowlist", () => {
    const container = renderHtml(
      '<div><span style="color:red">safe</span><iframe src="https://evil.com"></iframe>' +
        "<constructor>!</constructor></div>",
    );
    expect(container.firstElementChild!.innerHTML).toBe("safe!");
  });

  it("renders an image with lazy loading and no-referrer, skipping one without a src", () => {
    const container = renderHtml('<img src="/media/proof/p.jpg" alt="ruins"><img>');
    const imgs = container.querySelectorAll("img");
    expect(imgs).toHaveLength(1);
    expect(imgs[0]).toHaveAttribute("src", "/media/proof/p.jpg");
    expect(imgs[0]).toHaveAttribute("alt", "ruins");
    expect(imgs[0]).toHaveAttribute("loading", "lazy");
    expect(imgs[0]).toHaveAttribute("referrerpolicy", "no-referrer");
  });

  it("lifts an image out of paragraph markup", () => {
    const container = renderHtml('<p>see <img src="/media/proof/p.jpg"></p>');
    const lifted = container.firstElementChild!.firstElementChild!;
    expect(lifted.tagName).toBe("DIV");
    expect(lifted.querySelector("img")).not.toBeNull();
  });

  it("puts a graphic proof's images behind the age gate", () => {
    renderHtml('<img src="/media/proof/p.jpg">', true);
    expect(screen.getByRole("button", { name: /show/i })).toBeInTheDocument();
  });

  it("renders any https:// image src when no media host is pinned", () => {
    const container = renderHtml('<img src="https://d1234abcd.cloudfront.net/p.jpg">');
    expect(container.querySelectorAll("img")).toHaveLength(1);
  });

  it("renders the http://localhost dev-storage image src", () => {
    const container = renderHtml('<img src="http://localhost:8000/local-storage/p.jpg">');
    expect(container.querySelectorAll("img")).toHaveLength(1);
  });

  it.each([
    ["a javascript: src", "javascript:alert(1)"],
    ["a protocol-relative (//host) src", "//attacker.example/pixel.gif"],
    ["a backslash protocol-relative (/\\host) src", "/\\attacker.example/pixel.gif"],
    ["a tab-obfuscated protocol-relative src", "/\t/attacker.example/pixel.gif"],
    ["a placeholder:// src", "placeholder://shot.jpg"],
  ])("drops an image with %s", (_, src) => {
    expect(renderHtml(`<img src="${src}">`).querySelectorAll("img")).toHaveLength(0);
  });
});

describe("image host pinning (NEXT_PUBLIC_MEDIA_HOST)", () => {
  beforeEach(() => {
    vi.stubEnv("NEXT_PUBLIC_MEDIA_HOST", "cdn.example.net");
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it("renders an image served by the pinned host", () => {
    const container = renderHtml('<img src="https://cdn.example.net/proof/p.jpg">');
    expect(container.querySelectorAll("img")).toHaveLength(1);
  });

  it("drops an image served by any other https host", () => {
    const container = renderHtml('<img src="https://attacker.example/pixel.gif">');
    expect(container.querySelectorAll("img")).toHaveLength(0);
  });

  it("still renders a relative src", () => {
    const container = renderHtml('<img src="/media/proof/p.jpg">');
    expect(container.querySelectorAll("img")).toHaveLength(1);
  });

  it("drops the local-storage dev src, which a pinned build never mints", () => {
    const container = renderHtml('<img src="http://localhost:8000/local-storage/p.jpg">');
    expect(container.querySelectorAll("img")).toHaveLength(0);
  });

  it("also accepts NEXT_PUBLIC_LEGACY_MEDIA_HOST during a media host transition", () => {
    vi.stubEnv("NEXT_PUBLIC_LEGACY_MEDIA_HOST", "legacy.example.net");
    expect(
      renderHtml('<img src="https://legacy.example.net/proof/p.jpg">').querySelectorAll("img"),
    ).toHaveLength(1);
    expect(
      renderHtml('<img src="https://cdn.example.net/proof/p.jpg">').querySelectorAll("img"),
    ).toHaveLength(1);
    expect(
      renderHtml('<img src="https://attacker.example/pixel.gif">').querySelectorAll("img"),
    ).toHaveLength(0);
  });
});
