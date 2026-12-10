"use client";

import { eventLocation, eventPageSlots } from "@/components/event/EventDetailBody";
import { EventLayout } from "@/components/event/EventLayout";
import { EventByline } from "@/components/event/EventReadPage";
import { PAGE_TITLE_TEXT, PageColumns } from "@/components/ui/PageShell";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { cn } from "@/lib/cn";
import type { EventDetail, Media } from "@/types";

const EVENT_TITLE =
  "Yemeni government forces target a Houthi surveillance camera system with an FPV drone on the Al-Jawf front, Yemen.";
const SOURCE_URL = "https://x.com/ALyemennow/status/2115103177712550343";
const SOURCE_POSTER = "/landing/example-source-poster.webp";
const PROOF_IMAGE = "/landing/example-proof.webp";
const PROOF_ALT =
  "2x2 visual proof by MPGeoint comparing FPV drone frames from the Al-Jawf strike against satellite imagery of the desert ridge";

const SPECIMEN_OWNER = {
  id: "00000000-0000-0000-0000-000000000001",
  username: "MPGeoint",
  avatar_url: "/landing/example-author.webp",
};

const SPECIMEN_SOURCE_MEDIA: Media = {
  id: "00000000-0000-0000-0000-000000000002",
  role: "source",
  kind: "video",
  mime: "video/mp4",
  storage_url: "/landing/example-source.mp4",
  original_filename: "al-jawf-source.mp4",
  sha256: "0".repeat(64),
  original_sha256: null,
};

const SPECIMEN_PROOF_HTML = [
  `<p>7H77V5RC+3C<br/>${EVENT_TITLE}<br/>(2026-10-27~)<br/>[0:00-0:23] 15.890244, 45.171055<br/>@GeoConfirmed @viditbot<br/>Source: <a href="${SOURCE_URL}">${SOURCE_URL}</a></p>`,
  `<p><img src="${PROOF_IMAGE}" alt="${PROOF_ALT}" /></p>`,
].join("");

const SPECIMEN_EVENT: EventDetail = {
  id: "00000000-0000-0000-0000-000000000000",
  title: EVENT_TITLE,
  status: "geolocated",
  before_closed_status: null,
  close_reason: null,
  closed_at: null,
  origin: "x_bot",
  origin_url: null,
  occurred_date: "2026-10-27",
  occurred_time: null,
  created_at: "2026-10-27T15:27:00Z",
  geolocated_at: "2026-10-27T15:27:00Z",
  hidden_at: null,
  is_graphic: false,
  coords: { lat: 15.890244, lng: 45.171055 },
  owner: SPECIMEN_OWNER,
  geolocators: [],
  conflicts: [
    {
      id: "00000000-0000-0000-0000-000000000003",
      name: "Yemeni civil war",
      start_year: null,
      end_year: null,
      is_ongoing: true,
      tier: "major",
      wikidata_id: null,
    },
  ],
  tags: [],
  sources: [
    {
      id: "v1-0",
      title: "",
      role: "direct",
      capture_device: "drone",
      captured_at: null,
      capture_position: null,
      is_graphic: false,
      links: [
        {
          url: SOURCE_URL,
          posted_at: "2026-10-27T15:27:00Z",
          posted_at_precision: "instant",
          archived: null,
        },
      ],
      media: SPECIMEN_SOURCE_MEDIA,
      owner: SPECIMEN_OWNER,
      tags: [],
      version_no: 1,
      is_draft: false,
      head_id: null,
      current_version_no: null,
      warnings: [],
    },
  ],
  thumbnail: SPECIMEN_SOURCE_MEDIA,
  proof: SPECIMEN_PROOF_HTML,
  version_no: 1,
  version_zero: null,
  viewer_invite_pending: false,
};

export default function GeolocationSpecimen() {
  const slots = eventPageSlots(
    SPECIMEN_EVENT,
    eventLocation(SPECIMEN_EVENT, { pinPreview: false, zoom: 5 }),
    {
      sourceExtras: () => ({
        linkToSource: false,
        hideExport: true,
        poster: SOURCE_POSTER,
      }),
    },
  );

  return (
    <section
      aria-label="Example event record"
      className="border-t border-neutral-800 pt-10 space-y-6"
    >
      <SectionEyebrow title="Example event record" as="p" margin="none" />

      <PageColumns
        main={
          <header>
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="basis-56 grow min-w-0 space-y-2">
                <h2 className={cn(PAGE_TITLE_TEXT, "text-neutral-100")}>
                  {SPECIMEN_EVENT.title}
                </h2>
                <div className="text-sm text-neutral-400 wrap-anywhere">
                  <EventByline event={SPECIMEN_EVENT} />
                </div>
              </div>
            </div>
          </header>
        }
        side={null}
      />

      <EventLayout {...slots} />
    </section>
  );
}
