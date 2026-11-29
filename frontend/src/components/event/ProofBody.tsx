import { createElement, type ReactNode } from "react";
import parse, {
  domToReact,
  type DOMNode,
  type Element,
  type HTMLReactParserOptions,
} from "html-react-parser";

import { ProofImage } from "@/components/event/ProofImage";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { TEXT_LINK } from "@/components/ui/styles";
import { PROOF_TEXT_TAGS } from "@/lib/api-constants";
import { isElement, isSafeImageSrc, isSafeLinkHref, isText } from "@/lib/proofHtml";

/** The read view's class per tag the sanitizer keeps (`a` and `img` render as components), so
 *  a tag the backend adds fails the type-check. Any other tag renders its children only. */
const TAG_CLASSES: Record<Exclude<(typeof PROOF_TEXT_TAGS)[number], "a">, string | undefined> = {
  p: undefined,
  h2: "text-xl font-bold mt-4 mb-2",
  h3: "text-lg font-semibold mt-3 mb-2",
  strong: undefined,
  em: undefined,
  s: undefined,
  code: "px-1 py-0.5 rounded-sm bg-neutral-800 text-orange-300 text-xs",
  pre: "bg-neutral-950 border border-neutral-800 rounded-sm p-3 my-3 overflow-x-auto text-xs",
  ul: "list-disc pl-6 my-2 space-y-1",
  ol: "list-decimal pl-6 my-2 space-y-1",
  li: undefined,
  blockquote: "border-l-2 border-neutral-700 pl-4 my-3 text-neutral-400",
  hr: "my-4 border-neutral-800",
  br: undefined,
};

const VOID_TAGS = new Set(["hr", "br"]);

/** Options passed down, never inspected per node. `gateImages` carries `is_graphic` to the
 *  leaf that paints pixels, so proof imagery gets the same age confirmation as source media. */
interface ProofRenderOptions {
  gateImages?: boolean;
}

function containsImage(node: Element): boolean {
  return node.children.some(
    (c) => isElement(c) && (c.name === "img" || containsImage(c)),
  );
}

function parserOptions({ gateImages }: ProofRenderOptions): HTMLReactParserOptions {
  const options: HTMLReactParserOptions = {
    replace(node) {
      if (isText(node)) return undefined;
      // A script or style node is typed apart from "tag", so it drops with its text.
      if (!isElement(node)) return <></>;
      const children = () => domToReact(node.children as DOMNode[], options);
      const { name, attribs } = node;

      if (name === "img") {
        const src = attribs.src;
        if (!src || !isSafeImageSrc(src)) return <></>;
        // The one interactive leaf: a click opens the shared MediaLightbox (evidence is only
        // auditable at full size). See ProofImage.
        return <ProofImage src={src} alt={attribs.alt ?? ""} isGraphic={gateImages} />;
      }
      if (name === "a") {
        const href = attribs.href;
        if (!href || !isSafeLinkHref(href)) return <>{children()}</>;
        return (
          <OutboundLink href={href} ugc className={TEXT_LINK}>
            {children()}
          </OutboundLink>
        );
      }
      if (!Object.hasOwn(TAG_CLASSES, name)) return <>{children()}</>;

      const inPre =
        name === "code" && isElement(node.parent) && node.parent.name === "pre";
      // ProofImage paints block-level markup, which a <p> cannot hold.
      const tag = name === "p" && containsImage(node) ? "div" : name;
      return createElement(
        tag,
        { className: inPre ? undefined : TAG_CLASSES[name as keyof typeof TAG_CLASSES] },
        VOID_TAGS.has(name) ? undefined : children(),
      );
    },
  };
  return options;
}

/** A stored proof or case description (server-sanitized HTML) as React: allowlisted tags
 *  only, every attribute dropped but a safe link href and a safe image src. */
export function renderProof(
  html: string | null,
  options: ProofRenderOptions = {},
): ReactNode {
  if (!html) return null;
  return parse(html, parserOptions(options));
}
