import type { Metadata } from "next";
import { PageShell } from "@/components/ui/PageShell";
import { staticPageMetadata } from "../_og/metadata";
import { GuideHubContent } from "./GuideHubContent";

// Signed-in Guides hub (gated by `proxy.ts` and `guide/layout.tsx`), the post-registration
// landing page and linked from the rail and confirmation email.

const TITLE = "Guides";
const DESCRIPTION =
  "Learn how to use Vidit: orient yourself in the interface, build a proof, publish and review drafts, import existing work, run Assist, and organize Sources, Sites, and Cases.";

export const metadata: Metadata = staticPageMetadata({
  path: "/guide",
  title: TITLE,
  description: DESCRIPTION,
});

export default function GuideHubPage() {
  return (
    <PageShell title={TITLE} column="wide">
      <GuideHubContent />
    </PageShell>
  );
}
