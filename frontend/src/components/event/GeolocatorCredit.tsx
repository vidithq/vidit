"use client";

import type { EventDetail } from "@/types";
import { AuthorByline } from "@/components/ui/AuthorByline";
import { Card } from "@/components/ui/Card";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";

/** The event page's card for a reader the owner invited: what the invitation offers. */
export function GeolocatorInviteCard({ event }: { event: EventDetail }) {
  return (
    <Card as="section">
      <SectionEyebrow title="Geolocator invitation" margin="none" />
      <p className="text-sm text-neutral-300">
        <AuthorByline author={event.owner} prefix={false} /> invites you to share the credit of
        this geolocation. You are credited beside them; editing and closing stay with the owner.
      </p>
    </Card>
  );
}
