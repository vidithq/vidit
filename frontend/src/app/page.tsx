import type { Metadata } from "next";
import Link from "next/link";
import { TEXT_LINK } from "@/components/ui/styles";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { PageFrame } from "@/components/ui/PageFrame";
import { ActionIcon, buttonClasses } from "@/components/ui/Button";
import { BrandWordmark } from "@/components/ui/BrandMark";
import DemoVideo from "@/components/landing/DemoVideo";
import GeolocationSpecimen from "@/components/landing/GeolocationSpecimen";
import { getRuntimeConfig } from "@/lib/runtimeConfig";
import { staticPageMetadata } from "./_og/metadata";

// Public landing page, reachable without an account (see `PUBLIC_EXACT` in
// `proxy.ts`), alongside `/map` and all public records. Server component for
// SEO (no "use client"). `PageFrame` offsets it by `sm:pl-14` to keep the
// shared sidebar rail.
export const metadata: Metadata = staticPageMetadata({
  path: "/",
  title: "Vidit: archive and map conflict geolocations",
  description:
    "Vidit is the open source platform where OSINT and GEOINT analysts publish, archive, and share geolocated events from armed conflicts.",
});

const WORKFLOW_COLUMNS: {
  heading: string;
  items: { title: string; body: string }[];
}[] = [
  {
    heading: "Capture & preserve",
    items: [
      {
        title: "Permanent source preservation",
        body: "Uploaded images and videos are stored so cited sources survive deleted posts, vanished channels, and banned accounts.",
      },
      {
        title: "One-step X archive import",
        body: "Upload an X archive to backfill past geolocations as structured drafts ready for review and publication.",
      },
      {
        title: "Capture in thread with @ViditBot",
        body: "Mention @ViditBot under a geolocation post on X to save a structured draft without leaving your thread.",
      },
    ],
  },
  {
    heading: "Map & publish",
    items: [
      {
        title: "Structured proof and coordinates",
        body: "Pair source footage, visual proof comparisons, exact coordinates, and Plus Codes in one versioned record.",
      },
      {
        title: "One searchable map",
        body: "Filter geolocations by conflict, source kind, date range, or analyst. Public records stay readable without an account.",
      },
      {
        title: "Public portfolio and OSA export",
        body: "Maintain an indexed analyst profile with coverage insights and export in Open Standard for Analysts (OSA) on an open-source AGPL-3.0 codebase.",
      },
    ],
  },
];

const GITHUB_URL = "https://github.com/vidithq/vidit";

export default function LandingPage() {
  const demoVideoUrl = getRuntimeConfig().demoVideoUrl;
  const demoVideoIsFile =
    !!demoVideoUrl && /\.(mp4|webm|ogg|mov)(\?.*)?$/i.test(demoVideoUrl);

  return (
    <main className="bg-neutral-950 text-neutral-100">
      <PageFrame className="max-w-6xl pb-24">
        <header className="pt-14 pb-10 sm:pt-16 sm:pb-12">
          <h1 className="max-w-2xl text-3xl font-semibold tracking-tight leading-[1.12] text-neutral-100 sm:text-4xl">
            An open archive of conflict geolocations
          </h1>
          <p className="mt-4 max-w-xl text-sm leading-relaxed text-neutral-400 sm:text-base">
            Vidit is the{" "}
            <OutboundLink href={GITHUB_URL} className={TEXT_LINK}>
              open source
            </OutboundLink>{" "}
            platform where OSINT and GEOINT analysts publish, archive, and
            share geolocated events from armed conflicts.
          </p>
          <div className="mt-7 flex flex-wrap items-center gap-3">
            <Link href="/map" className={buttonClasses("primary")}>
              <ActionIcon action="map" />
              Explore the map
            </Link>
            <Link href="/methodology" className={buttonClasses("secondary")}>
              <ActionIcon action="guide" />
              Read methodology
            </Link>
            {demoVideoUrl && (
              <Link href="#demo" className={buttonClasses("ghost")}>
                <ActionIcon action="play" />
                Watch demo
              </Link>
            )}
          </div>
        </header>

        <section className="pb-16">
          <GeolocationSpecimen />
        </section>

        {demoVideoUrl && (
          <section id="demo" className="pb-16 scroll-mt-10">
            <p className="mb-3 font-mono text-[11px] uppercase tracking-wider text-neutral-500">
              Product walkthrough
            </p>
            <div className="aspect-video w-full overflow-hidden rounded-lg border border-neutral-800 bg-neutral-900">
              {demoVideoIsFile ? (
                <DemoVideo src={demoVideoUrl} />
              ) : (
                <iframe
                  src={demoVideoUrl}
                  title="Vidit product demo"
                  className="h-full w-full"
                  allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture"
                  allowFullScreen
                />
              )}
            </div>
          </section>
        )}

        <section
          aria-label="Geolocation workflow capabilities"
          className="border-t border-neutral-800 py-14"
        >
          <div className="grid gap-12 md:grid-cols-2 md:gap-10">
            {WORKFLOW_COLUMNS.map((column) => (
              <div key={column.heading}>
                <h2 className="font-mono text-xs font-medium uppercase tracking-wider text-neutral-400">
                  {column.heading}
                </h2>
                <dl className="mt-4 divide-y divide-neutral-800 border-t border-neutral-800">
                  {column.items.map((item) => (
                    <div key={item.title} className="py-4">
                      <dt className="text-sm font-medium text-neutral-100">
                        {item.title}
                      </dt>
                      <dd className="mt-1.5 text-[13px] leading-relaxed text-neutral-400">
                        {item.body}
                      </dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
        </section>

        <footer className="border-t border-neutral-800 pt-8 pb-8">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div className="flex items-center gap-2.5 text-xs text-neutral-400">
              <BrandWordmark className="text-sm text-neutral-100" />
              <span className="text-neutral-700" aria-hidden="true">
                ·
              </span>
              <span>AGPL-3.0 open source</span>
            </div>

            <nav
              aria-label="Footer navigation"
              className="flex flex-wrap items-center gap-x-5 gap-y-2 text-xs"
            >
              <Link href="/about" className={TEXT_LINK}>
                About
              </Link>
              <Link href="/methodology" className={TEXT_LINK}>
                Methodology
              </Link>
              <Link href="/guide" className={TEXT_LINK}>
                Guide
              </Link>
              <OutboundLink href={GITHUB_URL} className={TEXT_LINK}>
                GitHub
              </OutboundLink>
              <Link href="/legal" className={TEXT_LINK}>
                Legal notice
              </Link>
              <Link href="/terms" className={TEXT_LINK}>
                Terms of Service
              </Link>
              <Link href="/privacy" className={TEXT_LINK}>
                Privacy policy
              </Link>
            </nav>
          </div>
        </footer>
      </PageFrame>
    </main>
  );
}
