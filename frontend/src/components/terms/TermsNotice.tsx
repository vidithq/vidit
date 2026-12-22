"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { Callout } from "@/components/ui/Callout";
import { TEXT_LINK } from "@/components/ui/styles";
import { useAuth } from "@/contexts/AuthContext";
import { isAuthRoute } from "@/lib/auth-routes";

/** Asks an analyst who has not accepted the Terms of Service in force to read them. It floats at
 *  the foot of every page until they accept: reading stays open, and the server refuses writes. */
export default function TermsNotice() {
  const { user } = useAuth();
  const pathname = usePathname() ?? "/";
  if (!user?.needs_terms_acceptance || pathname === "/terms" || isAuthRoute(pathname)) return null;
  return (
    <div className="fixed inset-x-4 bottom-4 z-1200 mx-auto max-w-md">
      <Callout role="status" className="bg-neutral-950 shadow-lg">
        Accept the{" "}
        <Link href="/terms" className={TEXT_LINK}>
          Terms of Service
        </Link>{" "}
        to keep contributing. Until then, you can only read Vidit.
      </Callout>
    </div>
  );
}
