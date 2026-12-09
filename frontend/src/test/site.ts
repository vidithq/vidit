import type { Site, SiteContour, SiteListItem, SiteSource, Zone } from "@/lib/sites";
import { OWNER } from "./eventDetail";

export const SITE_ZONE: Zone = {
  type: "Polygon",
  coordinates: [
    [
      [30, 10],
      [30.01, 10],
      [30.01, 10.01],
      [30, 10.01],
      [30, 10],
    ],
  ],
};

export const siteSource = (overrides: Partial<SiteSource> = {}): SiteSource => ({
  id: "src1",
  title: "",
  role: "context",
  capture_device: "satellite",
  captured_at: "2026-09-07T10:30:00Z",
  capture_position: null,
  is_graphic: false,
  links: [],
  tags: [],
  media: null,
  warnings: [],
  version_no: 1,
  is_draft: false,
  head_id: null,
  current_version_no: null,
  provider: null,
  author: OWNER,
  note: null,
  created_at: "2026-10-01T00:00:00Z",
  ...overrides,
});

export const siteContour = (overrides: Partial<SiteContour> = {}): SiteContour => ({
  id: "c1",
  source_id: "src1",
  zone: SITE_ZONE,
  captured_at: "2026-09-07T10:30:00Z",
  author: OWNER,
  created_at: "2026-10-01T00:00:00Z",
  ...overrides,
});

export const siteRow = (overrides: Partial<Site> = {}): Site => ({
  id: "s1",
  name: "Depot",
  kind: "depot",
  zone: SITE_ZONE,
  centroid: { lat: 10.005, lng: 30.005 },
  contour_id: "c1",
  last_source: null,
  latest_link_effect: null,
  media: null,
  owner: OWNER,
  version_no: 1,
  hidden_at: null,
  sources: [siteSource()],
  contours: [siteContour()],
  linked_events: [],
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-09-08T00:00:00Z",
  ...overrides,
});

export const siteListItem = (overrides: Partial<SiteListItem> = {}): SiteListItem => ({
  id: "s1",
  name: "Depot",
  kind: "depot",
  zone: SITE_ZONE,
  centroid: { lat: 10.005, lng: 30.005 },
  contour_id: "c1",
  owner_id: OWNER.id,
  last_source: null,
  latest_link_effect: null,
  media: null,
  ...overrides,
});
