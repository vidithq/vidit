import type { Metadata } from "next";

import { caseMetaSegments, type Case } from "@/lib/cases";

import { ogFetch } from "../../_og/data";
import { articleMetadata } from "../../_og/metadata";

// The case page is a client component, so its metadata lives on the
// segment layout: this is the server half of `/cases/{id}`, and the only
// thing it renders is its children. Without the tags below a shared case
// link unfurls under the site-wide title and no card, whatever the generated
// `opengraph-image` in this folder produces.
//
// The layout also covers the `edit` child, which inherits the same title and
// card. That page is behind the auth wall and is never the URL anyone shares.
// `/cases/new` is a sibling of `[id]`, so it inherits nothing from here.

export async function generateMetadata({
  params,
}: {
  params: Promise<{ id: string }>;
}): Promise<Metadata> {
  const { id } = await params;
  const read = await ogFetch<Case>(`/cases/${encodeURIComponent(id)}`);

  // A failed upstream gets no tags (site-wide defaults inherit): "not found" would freeze into crawlers.
  if (read.status === "failed") return {};
  if (read.status === "missing") return articleMetadata({ found: false, noun: "Case" });

  const caseRecord = read.data;
  return articleMetadata({
    found: true,
    title: caseRecord.title,
    // Meta segments in the shared phrasing, then the description as plain text (meta tags carry no marks).
    segments: [...caseMetaSegments(caseRecord), caseRecord.description_text],
    owner: caseRecord.owner.username,
    url: `/cases/${encodeURIComponent(caseRecord.id)}`,
    publishedTime: caseRecord.created_at,
  });
}

export default function CaseLayout({ children }: { children: React.ReactNode }) {
  return children;
}
