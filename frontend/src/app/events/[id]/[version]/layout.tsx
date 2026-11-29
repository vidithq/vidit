import type { Metadata } from "next";
import { eventHref } from "@/lib/routes";
import { supersededVersionMetadata } from "../../../_og/metadata";

export async function generateMetadata({
  params,
}: {
  params: Promise<{ id: string }>;
}): Promise<Metadata> {
  const { id } = await params;
  return supersededVersionMetadata(eventHref(id));
}

export default function EventVersionLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return children;
}
