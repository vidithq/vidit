import type { Metadata } from "next";
import Link from "next/link";

import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
import {
  CONFIRMATION_TOKEN_MINUTES,
  PASSWORD_RESET_TOKEN_RETENTION_DAYS,
  REPORT_CONTACT_RETENTION_DAYS,
} from "@/lib/api-constants";
import { countLabel, formatMinutes } from "@/lib/format";
import { staticPageMetadata } from "../_og/metadata";

// Public privacy policy (see `PUBLIC_PREFIXES` in `proxy.ts`). Every claim is checked against the code that writes the data:
// `models/user.py`, `models/auth_event.py` + `services/audit.py` (connection log, no IP or user agent),
// `models/pending_registration.py` + `services/registration.py` (sign-up TTL), `services/maintenance.py` (sweeps),
// `models/content_report.py`, `models/assist_run.py`, `services/terms.py`. Change the code, change this page.

const TITLE = "Privacy policy";
const DESCRIPTION =
  "Data Vidit collects, purposes, retention periods and how to exercise your rights.";

export const metadata: Metadata = staticPageMetadata({
  path: "/privacy",
  title: TITLE,
  description: DESCRIPTION,
});

const CONTACT_EMAIL = "contact@vidit.app";

const PARAGRAPH = "text-sm text-neutral-300 leading-relaxed";
const LIST = "list-disc pl-5 space-y-2 text-sm text-neutral-300 leading-relaxed";

export default function PrivacyPage() {
  return (
    <PageShell title={TITLE} back backFallback="/about">
      <div className="space-y-6">
        <Card as="section">
          <SectionEyebrow title="Data collected" margin="none" />
          <ul className={LIST}>
            <li>
              <span className="text-neutral-100">Account</span>: email address,
              username, password hash, creation date. The username can be a
              pseudonym: no legal identity is requested.
            </li>
            <li>
              <span className="text-neutral-100">Profile</span>: bio, profile
              image URL and external links, all optional and provided by you.
            </li>
            <li>
              <span className="text-neutral-100">Linked accounts and bots</span>:
              the X or Bluesky account linked to your Vidit account. When a post
              mentions a bot, Vidit stores the handle of its author, the
              identifier of the post and the outcome, even without a Vidit
              account.
            </li>
            <li>
              <span className="text-neutral-100">Preferences</span>: display,
              notification and email choices, and the analysts you follow.
            </li>
            <li>
              <span className="text-neutral-100">Submitted content</span>:
              geolocations, media, proofs, sources and tags, published under
              your username. EXIF metadata is stripped from images on receipt.
            </li>
            <li>
              <span className="text-neutral-100">Assist runs</span>: the source,
              media, context, search area or target, steps and result of each
              run you start on the site or with a bot. A run is public under
              your username as soon as it starts.
            </li>
            <li>
              <span className="text-neutral-100">Terms of Service</span>: the
              version you accepted and the date.
            </li>
            <li>
              <span className="text-neutral-100">Authentication log</span>:
              account identifier, event type (login, failed login, logout,
              password reset request, completed reset, password change and
              registration events) and timestamp. Neither IP address nor user
              agent appears in it.
            </li>
            <li>
              <span className="text-neutral-100">Reports</span>: the reason,
              the report text, the good-faith declaration and, for takedown
              requests (except anonymous child sexual abuse reports under DSA
              article 16), the name or organization and email address you
              provide, plus your account identifier if you are signed in.
              Graphic-content flags and anonymous reports without contact
              details are not linked to anyone.
            </li>
            <li>
              <span className="text-neutral-100">Connection data</span>: the
              application uses your IP address only as a request rate-limiting
              key, and no table on the platform keeps it. The web server and the
              content delivery network can keep it in technical access logs for
              a limited time.
            </li>
            <li>
              <span className="text-neutral-100">Cookies</span>: a session
              cookie and an anti-CSRF cookie, both required for the site to
              work. No advertising cookies, no cross-site trackers.
            </li>
          </ul>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Purposes" margin="none" />
          <ul className={LIST}>
            <li>
              Maintain your account, authenticate you and send you service
              emails (registration confirmation, password reset).
            </li>
            <li>
              Publish the content you submit and attribute it to its author.
            </li>
            <li>
              Run the Assist analyses you start, and monitor their quality and
              misuse.
            </li>
            <li>
              Handle reports and moderate content that is illegal or was not
              flagged as sensitive.
            </li>
            <li>
              Protect the platform from abuse: request rate limiting and the
              authentication log, which serves to detect unusual activity on an
              account.
            </li>
          </ul>
          <p className={PARAGRAPH}>
            The legal bases are the performance of the Terms of Service for the
            account, publication and Assist, the legitimate interest in keeping
            the platform safe and reliable for security, moderation and quality,
            legal obligations for the handling of illegal content, and your
            consent for release emails.
          </p>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Retention periods" margin="none" />
          <ul className={LIST}>
            <li>
              Account data and published content are kept for as long as the
              account exists.
            </li>
            <li>
              An unconfirmed registration expires after{" "}
              {formatMinutes(CONFIRMATION_TOKEN_MINUTES)} and its row is
              deleted.
            </li>
            <li>
              Expired confirmation and reset tokens are deleted as soon as they
              expire; used tokens are deleted after{" "}
              {countLabel(PASSWORD_RESET_TOKEN_RETENTION_DAYS, "day")}.
            </li>
            <li>
              The release email consent record is kept for as long as the
              account exists, so it can show when you gave and withdrew it.
            </li>
            <li>
              Closing an account leaves its Assist runs readable at their
              address. Permanent deletion of the account erases them, and you
              can ask for the removal of a run at any time. The Assist service
              can keep a technical trace of a run without a time limit.
            </li>
            <li>
              The record of the Terms of Service you accepted is kept for as
              long as the account exists.
            </li>
            <li>
              The authentication log and report moderation records are kept
              without a time limit: they establish what happened on an account
              and what was decided about a content item. The reporter&apos;s
              name and email address on a resolved report are erased
              automatically after{" "}
              {countLabel(REPORT_CONTACT_RETENTION_DAYS, "day")}.
            </li>
            <li>
              Closing an account removes the account and its contributions from
              public view, except Assist runs, sources that another analyst
              cites and geolocations credited to several analysts. Permanent
              deletion, which also erases the stored files, is carried out on
              request.
            </li>
            <li>
              Backups can keep a copy of erased data after a permanent deletion.
              They serve only to restore the service.
            </li>
            <li>
              A geolocation credited to several analysts belongs to the record
              of each. When its owner&apos;s account is closed or permanently
              deleted, it passes to the analyst credited earliest and stays
              published with its files, including those the closed account
              uploaded.
            </li>
          </ul>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Recipients" margin="none" />
          <p className={PARAGRAPH}>
            Data is not sold. It is processed by the technical providers the
            site needs to run: application and database hosting, file storage,
            service email delivery and operational logs. The content you
            publish is, by nature, public.
          </p>
          <p className={PARAGRAPH}>
            When you start an Assist run, its media and context are sent to
            providers of artificial intelligence models, which can be outside
            the European Union. The{" "}
            <Link href="/terms" className={TEXT_LINK}>
              Terms of Service
            </Link>{" "}
            name the service they go through.
          </p>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Your rights" margin="none" />
          <p className={PARAGRAPH}>
            You have the right to access, rectify and delete your data, as well
            as the right to object to and to restrict processing, to receive the
            data you provided, and to withdraw your consent. The username,
            bio, profile image and external links can be edited directly from
            your settings.
          </p>
          <p className={PARAGRAPH}>
            For everything else, write to{" "}
            <a href={`mailto:${CONTACT_EMAIL}`} className={TEXT_LINK}>
              {CONTACT_EMAIL}
            </a>{" "}
            from the address linked to the account. You can also lodge a
            complaint with the CNIL, the French data protection authority.
          </p>
        </Card>

        <Card as="section">
          <SectionEyebrow title="Publisher and hosting providers" margin="none" />
          <p className={PARAGRAPH}>
            The identity of the hosting providers and how to send notices are
            set out in the{" "}
            <Link href="/legal" className={TEXT_LINK}>
              legal notice
            </Link>
            .
          </p>
        </Card>
      </div>
    </PageShell>
  );
}
