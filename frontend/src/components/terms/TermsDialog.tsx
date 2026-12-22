"use client";

import { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { ActionIcon, Button, buttonClasses } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { useAuth } from "@/contexts/AuthContext";
import { isAuthRoute } from "@/lib/auth-routes";

/** Asks an analyst who has not accepted the Terms of Service in force to read them. Closing it
 *  lasts until the next page load: reading stays open, and the server refuses writes. */
export default function TermsDialog() {
  const { user } = useAuth();
  const pathname = usePathname() ?? "/";
  const [closed, setClosed] = useState(false);
  if (closed || !user?.needs_terms_acceptance) return null;
  if (pathname === "/terms" || isAuthRoute(pathname)) return null;
  const close = () => setClosed(true);
  return (
    <Dialog title="Terms of Service" onClose={close} showClose={false}>
      <p className="text-neutral-300">
        Read and accept the Terms of Service to keep contributing. Until then, you can only read
        Vidit.
      </p>
      <div className="flex justify-end gap-2">
        <Button action="cancel" variant="ghost" onClick={close}>
          Later
        </Button>
        <Link href="/terms" className={buttonClasses("primary")}>
          <ActionIcon action="continue" />
          Read the terms
        </Link>
      </div>
    </Dialog>
  );
}
