import type { Metadata } from "next";
import { siteHref } from "@/lib/sites";
import { supersededVersionMetadata } from "../../../_og/metadata";

export async function generateMetadata({
  params,
}: {
  params: Promise<{ id: string }>;
}): Promise<Metadata> {
  const { id } = await params;
  return supersededVersionMetadata(siteHref(id));
}

export default function SiteVersionLayout({ children }: { children: React.ReactNode }) {
  return children;
}
