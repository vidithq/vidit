"use client";

import dynamic from "next/dynamic";

export const LazyRichTextEditor = dynamic(() => import("./RichTextEditor"), { ssr: false });
