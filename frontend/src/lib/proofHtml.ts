import {
  htmlToDOM,
  type DOMNode,
  type Element,
  type Text,
} from "html-react-parser";

import { LOCAL_STORAGE_URL_PREFIX } from "./api-constants";
import { parseHttp } from "./format";
import { allowedMediaHosts } from "./mediaUrls";

// Type tags, not class checks: the parser's ESM and CJS builds load separate copies of the node
// classes.
export const isElement = (node: unknown): node is Element =>
  (node as { type?: string } | null)?.type === "tag";

export const isText = (node: DOMNode): node is Text => node.type === "text";

/** Mirrors backend `core/urls.py::safe_link_href`; change both. */
export function isSafeLinkHref(href: string): boolean {
  return parseHttp(href) !== null;
}

/** Mirrors backend `sanitize._safe_image_src`; change both. Normalises like a browser (WHATWG)
 *  first, so `/\host` and `/<TAB>/host` reduce to the protocol-relative `//host`. */
export function isSafeImageSrc(src: string): boolean {
  const normalized = src.replace(/[\t\r\n]/g, "").replace(/\\/g, "/");
  if (normalized.slice(0, 2) === "//") return false;
  if (src.startsWith("/")) return true;
  const mediaHosts = allowedMediaHosts();
  if (mediaHosts.length === 0 && src.startsWith(LOCAL_STORAGE_URL_PREFIX)) return true;
  let parsed: URL;
  try {
    parsed = new URL(src);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:") return false;
  return mediaHosts.length > 0 ? mediaHosts.includes(parsed.hostname) : true;
}

const LINE_TAGS = new Set(["p", "h2", "h3", "li", "blockquote", "pre", "hr", "ul", "ol"]);

/** Mirrors backend `sanitize.html_text`; change both. The description counter measures this
 *  string against the server's cap, so a divergence lets a body through that the server 422s. */
export function htmlText(html: string | null): string {
  if (!html) return "";
  const lines: string[] = [];
  let current = "";
  const flush = (): void => {
    const line = current.trim();
    current = "";
    if (line) lines.push(line);
  };
  const walk = (nodes: DOMNode[]): void => {
    for (const node of nodes) {
      if (isText(node)) {
        node.data
          .split("\n")
          .forEach((part, i) => {
            if (i > 0) flush();
            current += part;
          });
      } else if (isElement(node)) {
        if (node.name === "br") {
          flush();
          continue;
        }
        const block = LINE_TAGS.has(node.name);
        if (block) flush();
        walk(node.children as DOMNode[]);
        if (block) flush();
      }
    }
  };
  walk(htmlToDOM(html));
  flush();
  return lines.join("\n");
}

/** Every image `src` the body carries, in document order. Mirrors
 *  `sanitize.extract_image_srcs`: a `src` string is what counts on both sides. */
export function proofImageSrcs(html: string | null): string[] {
  if (!html) return [];
  const srcs: string[] = [];
  const walk = (nodes: DOMNode[]): void => {
    for (const node of nodes) {
      if (!isElement(node)) continue;
      if (node.name === "img" && node.attribs.src !== undefined) srcs.push(node.attribs.src);
      walk(node.children as DOMNode[]);
    }
  };
  walk(htmlToDOM(html));
  return srcs;
}

/** The images of the form's body `html` that the stored body `stored` already holds, in order,
 *  once each: the stored proof images the form still shows. */
export function storedProofImages(html: string | null, stored: string | null): string[] {
  const kept = new Set(proofImageSrcs(stored));
  return [...new Set(proofImageSrcs(html))].filter((src) => kept.has(src));
}

/** True when the proof carries at least one image: a geolocation's proof is a source and
 *  satellite cross-reference, and text alone can't be audited. The server enforces it in
 *  `events._require_proof_image` over the same srcs. */
export function proofHasImage(html: string | null): boolean {
  return proofImageSrcs(html).length > 0;
}
