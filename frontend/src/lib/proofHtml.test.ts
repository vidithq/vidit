import { describe, expect, it } from "vitest";

import { htmlText, proofHasImage, storedProofImages } from "./proofHtml";

describe("proofHasImage", () => {
  it("is false for a missing or text-only proof", () => {
    expect(proofHasImage(null)).toBe(false);
    expect(proofHasImage("<p>just words</p>")).toBe(false);
  });

  it("is true for a top-level image", () => {
    expect(proofHasImage('<p>see:</p><img src="https://x/y.jpg">')).toBe(true);
  });

  it("is false for an image carrying no src", () => {
    // The server counts srcs, not tags (`sanitize.extract_image_srcs`), so a srcless image must
    // not clear the proof-image floor.
    expect(proofHasImage("<img>")).toBe(false);
  });

  it("finds an image nested inside another tag", () => {
    expect(proofHasImage('<blockquote><img src="https://x/y.jpg"></blockquote>')).toBe(true);
  });

  it("ignores an img tag spelled out as text", () => {
    expect(proofHasImage("<p>&lt;img src=&quot;https://x/y.jpg&quot;&gt;</p>")).toBe(false);
  });
});

describe("htmlText", () => {
  it("joins paragraphs with one newline", () => {
    expect(htmlText("<p>First.</p><p>Second.</p>")).toBe("First.\nSecond.");
  });

  it("breaks at newlines in text and drops blank lines", () => {
    expect(htmlText("<p>a\n\nb</p>")).toBe("a\nb");
    expect(htmlText("<pre><code>x\n  y\n\nz</code></pre>")).toBe("x\ny\nz");
    expect(htmlText("<p>a<br>b</p><ul><li><p>c</p></li></ul>")).toBe("a\nb\nc");
  });

  it("concatenates the runs of one paragraph, marks and links included", () => {
    expect(
      htmlText('<p>Strikes on <strong>Kupiansk</strong> in <a href="https://x.com">March</a>.</p>'),
    ).toBe("Strikes on Kupiansk in March.");
  });

  it("decodes entities", () => {
    expect(htmlText("<p>Fish &amp; chips &lt;3 &quot;q&quot; &#39;a&#39; caf&eacute;</p>")).toBe(
      "Fish & chips <3 \"q\" 'a' café",
    );
  });

  it("gives each list item its own line, nested lists included", () => {
    expect(htmlText("<ul><li><p>One</p><ul><li>Inner</li></ul></li><li>Two</li></ul>")).toBe(
      "One\nInner\nTwo",
    );
  });

  it("breaks a line at a heading, a blockquote, a code block and a <br>", () => {
    expect(
      htmlText(
        "<h2>Kupiansk</h2><h3>Rail</h3><blockquote>Quoted.</blockquote>" +
          "<pre><code>x = 1</code></pre><p>Before<br>After</p>",
      ),
    ).toBe("Kupiansk\nRail\nQuoted.\nx = 1\nBefore\nAfter");
  });

  it("drops blank lines and strips each line", () => {
    expect(htmlText("<p></p><p>  Spaced  </p><p>   </p><hr><p>End</p>")).toBe("Spaced\nEnd");
  });

  it("reads an empty body, and a missing one, as no text", () => {
    expect(htmlText("")).toBe("");
    expect(htmlText("<p></p>")).toBe("");
    expect(htmlText(null)).toBe("");
  });

  it("gives an image no text of its own", () => {
    expect(htmlText('<img src="https://x/y.jpg" alt="ruins"><p>Caption</p>')).toBe("Caption");
  });
});

describe("storedProofImages", () => {
  it("keeps the stored images the form still shows, in its order, once each", () => {
    const img = (src: string) => `<img src="${src}">`;
    const stored = `<p>x</p>${img("https://cdn/a.jpg")}${img("https://cdn/b.jpg")}`;
    const form = `${img("https://cdn/b.jpg")}${img("https://cdn/new.jpg")}${img("https://cdn/a.jpg")}${img("https://cdn/b.jpg")}`;
    expect(storedProofImages(form, stored)).toEqual(["https://cdn/b.jpg", "https://cdn/a.jpg"]);
    expect(storedProofImages(form, null)).toEqual([]);
  });
});
