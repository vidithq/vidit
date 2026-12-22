import type { Metadata } from "next";

import { TermsDocument } from "@/components/terms/TermsDocument";
import { staticPageMetadata } from "../_og/metadata";

// Public (see `PUBLIC_PREFIXES` in `proxy.ts`): read before an account exists.

export const metadata: Metadata = staticPageMetadata({
  path: "/terms",
  title: "Terms of Service",
  description: "The rules for using Vidit and publishing on it.",
});

export default function TermsPage() {
  return <TermsDocument />;
}
