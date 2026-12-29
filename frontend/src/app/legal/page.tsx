import type { Metadata } from "next";
import Link from "next/link";

import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
import { OutboundLink } from "@/components/ui/OutboundLink";
import { getLegalHosts } from "@/lib/legalHosts";
import { staticPageMetadata } from "../_og/metadata";

// Public legal notice (see `PUBLIC_PREFIXES` in `proxy.ts`). The publisher is non-professional under LCEN article
// 1-1, II, so only the hosting providers are named, plus a contact address; the maintainer's identity is held by the hosts.

const TITLE = "Legal notice";
const DESCRIPTION =
  "Publisher, hosting providers and contact for Vidit, an open OSINT geolocation platform.";

export const metadata: Metadata = staticPageMetadata({
  path: "/legal",
  title: TITLE,
  description: DESCRIPTION,
});

const CONTACT_EMAIL = "contact@vidit.app";

const PARAGRAPH = "text-sm text-neutral-300 leading-relaxed";

export default function LegalPage() {
  const hosts = getLegalHosts();
  return (
    <PageShell title={TITLE} back backFallback="/about">
      <div className="space-y-6">
        <Card as="section">
          <SectionEyebrow title="Site publisher" margin="none" />
          <p className={PARAGRAPH}>
            Vidit is published on a non-professional basis by a private
            individual. In accordance with article 1-1, II of French law
            no. 2004-575 of 21 June 2004 on confidence in the digital economy
            (LCEN), the publisher has chosen not to make their identity public.
            The publisher&apos;s identifying details are held by the hosting
            providers, who keep them at the disposal of the judicial authority.
          </p>
          <p className={PARAGRAPH}>
            Publication director: the publisher, reachable at the contact
            address below.
          </p>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Hosting providers" margin="none" />
          {hosts.length === 0 ? (
            <p className={PARAGRAPH}>
              The operator of this instance has not listed its hosting
              providers. Write to the contact address below to ask for them.
            </p>
          ) : (
            hosts.map((host, index) => (
              <p key={`${host.name}-${index}`} className={PARAGRAPH}>
                <span className="text-neutral-100">{host.name}</span>:{" "}
                {host.role}
                <br />
                {host.address}
                {host.site && (
                  <>
                    <br />
                    <OutboundLink href={host.site} className={TEXT_LINK}>
                      {host.site}
                    </OutboundLink>
                  </>
                )}
              </p>
            ))
          )}
        </Card>

        <Card as="section">
          <SectionEyebrow title="Contact and reports" margin="none" />
          <p className={PARAGRAPH}>
            Single point of contact for users and for the authorities, under
            articles 11 and 12 of Regulation (EU) 2022/2065 (Digital Services
            Act):{" "}
            <a href={`mailto:${CONTACT_EMAIL}`} className={TEXT_LINK}>
              {CONTACT_EMAIL}
            </a>
            . Write in English or French.
          </p>
          <p className={PARAGRAPH}>
            Send any request, notice of illegal content or intellectual property
            complaint to the same address. Every published content item can also be reported from its own
            page, without an account, using the red &quot;Report&quot; button.
            Takedown reports collect the elements required by article 16 of the
            DSA (reason, name, email address except for anonymous child sexual
            abuse reports, and good-faith declaration). Reports are reviewed by
            an administrator, who sends a receipt and the decision by email when
            an address is provided, and can remove the content from public view.
          </p>
          <p className={PARAGRAPH}>
            Anyone named or identifiable in a publication has a right of reply.
            Send the request to the contact address, or to the hosting provider
            of the site, which forwards it to the publisher.
          </p>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Content and liability" margin="none" />
          <p className={PARAGRAPH}>
            The geolocations, media and analyses published on Vidit are
            submitted by their authors, who remain responsible for them and for
            the Assist runs they start. The{" "}
            <Link href="/terms" className={TEXT_LINK}>
              Terms of Service
            </Link>{" "}
            set the rules they accept. Each publication shows its author and
            its original source. The publisher
            acts promptly to remove manifestly illegal content notified under
            the conditions set by law.
          </p>
          <p className={PARAGRAPH}>
            The platform&apos;s source code is released under the AGPL-3.0
            license.
          </p>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Personal data" margin="none" />
          <p className={PARAGRAPH}>
            The data processed, the purposes, the retention periods and how to
            exercise your rights are described in the{" "}
            <Link href="/privacy" className={TEXT_LINK}>
              privacy policy
            </Link>
            .
          </p>
        </Card>
      </div>
    </PageShell>
  );
}
