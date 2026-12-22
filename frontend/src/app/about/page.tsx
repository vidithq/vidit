import type { Metadata } from "next";
import Link from "next/link";
import {
  ShieldCheck,
  Users,
  AtSign,
  Bot,
  MessageCircle,
  Mail,
  Lock,
  Coins,
  BookOpen,
  Compass,
  Crosshair,
  Import,
  FileLock,
  Scale,
  ScrollText,
  type LucideIcon,
} from "lucide-react";
import { PageShell } from "@/components/ui/PageShell";
import { Card } from "@/components/ui/Card";
import { SectionEyebrow } from "@/components/ui/SectionEyebrow";
import { TEXT_LINK } from "@/components/ui/styles";
import { LinkRow } from "@/components/ui/LinkRow";
import { staticPageMetadata } from "../_og/metadata";

// Same openGraph + twitter shape as the landing; the root image files supply the image.
export const metadata: Metadata = staticPageMetadata({
  path: "/about",
  title: "About Vidit",
  description:
    "Commitments, funding, and privacy posture behind Vidit, the open OSINT/GEOINT platform for archiving and mapping conflict geolocations.",
  shareDescription: "Commitments, funding, and privacy posture behind Vidit.",
});

const COMMITMENTS = [
  {
    title: "Free for analysts, forever",
    body: "Vidit will always be free for analysts. No ads, no paywalls, no subscription, no upsell, ever. The people doing the work shouldn't be the ones funding the platform. That is a hard constraint, not a launch promotion.",
  },
  {
    title: "Attribution we can enforce",
    body: "Twitter and Telegram can't help you when a media outlet reuses your geolocation without crediting you. Vidit will. We'll formalise the licence terms before open registration and pursue uncredited reuse as a project commitment. As the legal entity hosting the work, the platform can give the community a piece of standing it doesn't get from social media.",
  },
  {
    title: "Your work, kept safe and verifiable",
    body: "Every file you submit is copied to our own storage the instant it lands: images stripped of EXIF and location metadata to protect you (video metadata stripping is coming), fingerprinted with a SHA-256 content hash, and held under a retention lock so it can't be silently altered or deleted. The geolocation you submit today still resolves a year from now, even if the original post is gone.",
  },
  {
    title: "Transparency",
    body: "Every geolocation displays its source URL, the analyst behind it, and the event date. The submission stays publicly tied to the analyst who posted it.",
  },
];

// Lucide dropped brand icons; GitHub is a footer link instead.
const CONTACT = [
  {
    icon: AtSign,
    label: "X / Twitter",
    value: "@vidithq",
    href: "https://x.com/vidithq",
    external: true,
  },
  {
    icon: MessageCircle,
    label: "Discord",
    value: "discord.gg/T5syUscsqr",
    href: "https://discord.gg/T5syUscsqr",
    external: true,
  },
  {
    icon: Mail,
    label: "Email",
    value: "contact@vidit.app",
    href: "mailto:contact@vidit.app",
    external: false,
  },
];

// Guides hub (the rail has no per-guide entry); Getting started leads since it teaches the whole loop.
const GUIDES = [
  {
    icon: Compass,
    label: "Getting started",
    value: "Find your way around Vidit",
    href: "/guide",
  },
  {
    icon: Crosshair,
    label: "Methodology",
    value: "Building a proof",
    href: "/methodology",
  },
  {
    icon: Import,
    label: "Import guide",
    value: "Import your work from X",
    href: "/import",
  },
  {
    icon: Bot,
    label: "Bot guide",
    value: "Use @ViditBot on X",
    href: "/bot",
  },
];

const LEGAL = [
  {
    icon: Scale,
    label: "Legal notice",
    value: "Publisher, hosts and contact",
    href: "/legal",
  },
  {
    icon: ScrollText,
    label: "Terms of Service",
    value: "Rules for using Vidit",
    href: "/terms",
  },
  {
    icon: FileLock,
    label: "Privacy policy",
    value: "Your data and your rights",
    href: "/privacy",
  },
];

interface SectionProps {
  icon: LucideIcon;
  title: string;
  dense?: boolean;
  children: React.ReactNode;
}

function Section({ icon: Icon, title, dense, children }: SectionProps) {
  return (
    <Card as="section" dense={dense}>
      <div className="flex items-center gap-2.5">
        <span className="size-7 rounded-md bg-neutral-800 border border-neutral-700 flex items-center justify-center text-neutral-400 shrink-0">
          <Icon size={14} />
        </span>
        <SectionEyebrow variant="heading" title={title} />
      </div>
      <div className="space-y-3">{children}</div>
    </Card>
  );
}

type Row = {
  icon: LucideIcon;
  label: string;
  value: string;
  href: string;
  external?: boolean;
};

function LinkRows({ rows }: { rows: Row[] }) {
  return (
    <div className="space-y-2">
      {rows.map(({ icon, label, value, href, external }) => (
        <LinkRow
          key={label}
          icon={icon}
          label={label}
          value={value}
          href={href}
          external={external ?? false}
        />
      ))}
    </div>
  );
}

export default function AboutPage() {
  return (
    <PageShell
      title="About"
      railLabel="Links"
      narrowRail="below"
      rail={
        <div className="space-y-6">
          <Section dense icon={BookOpen} title="Guides">
            <LinkRows rows={GUIDES} />
          </Section>
          <Section dense icon={MessageCircle} title="Stay in touch">
            <LinkRows rows={CONTACT} />
          </Section>
          <Section dense icon={Scale} title="Legal">
            <LinkRows rows={LEGAL} />
          </Section>
        </div>
      }
    >
      <Section
        icon={ShieldCheck}
        title="Commitments"
      >
        <ul className="space-y-3">
          {COMMITMENTS.map(({ title, body }) => (
            <li key={title}>
              <p className="text-sm font-medium text-neutral-100">{title}</p>
              <p className="text-sm text-neutral-300 mt-0.5 leading-relaxed">
                {body}
              </p>
            </li>
          ))}
        </ul>
      </Section>

      <Section
        icon={Coins}
        title="Funding"
      >
        <p className="text-sm text-neutral-300 leading-relaxed">
          The aim is independence and longevity, not maximising revenue. In
          the long run, if the model works, the goal is to redistribute
          meaningful income back to the analysts whose geolocations the
          platform is built on. That is an ambition, not a promise.
        </p>
        <p className="text-sm text-neutral-300 leading-relaxed">
          Longer-term, the platform needs to cover its own costs without
          leaning on analysts. In rough order of preference: voluntary
          donations from people who find Vidit useful; a community crowdfund
          if the beta cohort feels the project deserves one; paid surfaces
          aimed at the people who <em>use</em> the community&apos;s work
          rather than the people doing it (alert subscriptions for
          newsrooms, API access for aggregators, custom integrations for
          institutional users).
        </p>
        <p className="text-sm text-neutral-300 leading-relaxed">
          Today, Vidit is a hobby project. All running costs (hosting,
          domain, storage, CDN, email) come out of one person&apos;s pocket.
          No investor, no grant, no ad revenue, no data resale.
        </p>
      </Section>

      <Section
        icon={Lock}
        title="Privacy"
      >
        <p className="text-sm text-neutral-300 leading-relaxed">
          Vidit only collects what it needs to operate: your email and
          username, the geolocations you submit, and sign-in timestamps.
          Vidit does not store IP addresses; network-level context exists
          only in reverse-proxy and CDN access logs, outside the application.
          Everything is hosted in Europe today; the long-term ambition is a
          fully sovereign, self-hosted infrastructure that matches the
          threat model the community works under.
        </p>
        <p className="text-sm text-neutral-300 leading-relaxed">
          <span className="text-neutral-100 font-medium">
            Pseudonymous accounts are welcome.
          </span>{" "}
          We don&apos;t require legal names, we won&apos;t ask you to identify
          yourself, and we recommend using whatever handle you already use in
          the OSINT/GEOINT community. Operational security matters in this
          work; the platform is built around that.
        </p>
        <p className="text-sm text-neutral-300 leading-relaxed">
          We don&apos;t share user data with third parties, we don&apos;t run
          ads or cross-site trackers, we don&apos;t build user profiles, and
          we don&apos;t resell data. To delete your account and your
          submissions, email{" "}
          <a
            href="mailto:contact@vidit.app"
            className={TEXT_LINK}
          >
            contact@vidit.app
          </a>{" "}
          from the address tied to the account, and we&apos;ll handle it. The{" "}
          <Link href="/privacy" className={TEXT_LINK}>
            privacy policy
          </Link>{" "}
          lists the data Vidit stores and how long it keeps it.
        </p>
      </Section>

      <Section
        icon={Users}
        title="Behind Vidit"
      >
        <p className="text-sm text-neutral-300 leading-relaxed">
          Vidit is a one-person project, maintained pseudonymously under
          operational security similar to the analysts the platform serves.
          Trust rests on the AGPL-3.0 guarantee and the auditable codebase,
          not on the maintainer&apos;s identity. The maintainer has followed
          the OSINT/GEOINT community for years on Twitter and Discord. As
          Vidit grows, so will the team.
        </p>
      </Section>
    </PageShell>
  );
}
