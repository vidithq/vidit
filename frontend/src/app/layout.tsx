import type { Metadata, Viewport } from "next";
import { IBM_Plex_Mono, Montserrat } from "next/font/google";
import "./globals.css";
import { Providers } from "./providers";
import Sidebar from "@/components/Sidebar";
import BetaBanner from "@/components/BetaBanner";
import SessionEndedNotice from "@/components/SessionEndedNotice";
import TermsDialog from "@/components/terms/TermsDialog";
import { readServerRuntimeConfig, serializeRuntimeConfig } from "@/lib/runtimeConfig";

export const dynamic = "force-dynamic";

const montserrat = Montserrat({
  subsets: ["latin", "cyrillic"],
  variable: "--font-montserrat",
});

const ibmPlexMono = IBM_Plex_Mono({
  subsets: ["latin", "cyrillic"],
  weight: ["400", "500"],
  variable: "--font-ibm-plex-mono",
});

export const metadata: Metadata = {
  // Pins metadata URLs to the canonical host so crawlers do not publish an internal or preview alias.
  metadataBase: new URL("https://vidit.app"),
  title: "Vidit: OSINT/GEOINT Platform",
  description:
    "Archive and visualize geolocations of conflict-related events worldwide.",
};

// `cover` lets the page paint into the display cutout and the home-indicator
// band instead of the browser letterboxing the whole document inside the safe
// rectangle, which is what makes the standalone install (`app/manifest.ts`
// declares `display: "standalone"`) read as an app rather than as a page with
// two bars of dead colour. The chrome that sits on a screen edge takes the
// insets back for itself through the `safe-*` utilities in `globals.css`.
export const viewport: Viewport = {
  viewportFit: "cover",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const runtimeConfigScript = `window.__VIDIT_CONFIG__=${serializeRuntimeConfig(readServerRuntimeConfig())};`;
  return (
    // The inline script below sets `data-palette` and `data-theme` before hydration; suppress the attribute-mismatch warning on this element.
    <html lang="en" suppressHydrationWarning>
      <head>
        {/* Injects server runtime configuration before hydration so one container image serves any instance. */}
        <script dangerouslySetInnerHTML={{ __html: runtimeConfigScript }} />
        {/* Applies the saved palette and theme before first paint to avoid a flash; sets only attributes, so a bad stored value is inert. */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              "(function(){try{var d=document.documentElement.dataset,p=localStorage.getItem('vidit:palette'),t=localStorage.getItem('vidit:theme');if(p)d.palette=p;if(t)d.theme=t;}catch(e){}})();",
          }}
        />
      </head>
      <body
        className={`${montserrat.variable} ${ibmPlexMono.variable} font-sans bg-neutral-950 text-neutral-100 min-h-dvh`}
      >
        <Providers>
          <Sidebar />
          <BetaBanner />
          <SessionEndedNotice />
          <TermsDialog />
          {children}
        </Providers>
      </body>
    </html>
  );
}
