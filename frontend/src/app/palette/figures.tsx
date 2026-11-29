"use client";

import { Download, Upload } from "lucide-react";

import { NumberedSteps } from "@/components/ui/NumberedSteps";
import { ProgressSteps } from "@/components/ui/ProgressSteps";
import { Variant, type PaletteCategory } from "./shared";

const IMPORT_STEPS = [
  "Filtering out private data",
  "Uploading your archive",
  "Queued for import",
  "Extracting geolocations",
  "Done",
];

const NARROW = "w-full max-w-xs";

export const FIGURES: PaletteCategory = {
  id: "figures",
  title: "Figures and steps",
  entries: [
    {
      entry: "NumberedSteps", tier: "high",
      demo: (
        <>
          <Variant label="plain" className={NARROW}>
            <NumberedSteps
              steps={[
                {
                  title: "Pin the visual anchors",
                  body: "Three or more durable features: signage, road geometry, building footprints.",
                },
                {
                  title: "Cross-reference on satellite imagery",
                  body: "Confirm shape, scale, and relative position.",
                },
              ]}
            />
          </Variant>
          <Variant label="boxed" className={NARROW}>
            <NumberedSteps
              variant="boxed"
              steps={[
                { icon: Download, title: "Download the .zip", body: "Save the archive X built for you." },
                {
                  icon: Upload,
                  title: "Upload it here",
                  body: "We map the geolocations in your posts for you to review.",
                },
              ]}
            />
          </Variant>
        </>
      ),
    },
    {
      entry: "ProgressSteps", tier: "high",
      demo: (
        <>
          <Variant label="progress" className={NARROW}>
            <ProgressSteps
              steps={[
                {
                  label: IMPORT_STEPS[0],
                  detail: "DMs, messages and account data never leave your device.",
                  keepDetail: true,
                },
                { label: IMPORT_STEPS[1], progress: 0.62, detail: "381 MB of 612 MB" },
                ...IMPORT_STEPS.slice(2).map((label) => ({ label })),
              ]}
              active={1}
            />
          </Variant>
          <Variant label="spinner" className={NARROW}>
            <ProgressSteps
              steps={IMPORT_STEPS.map((label, i) =>
                i === 2 ? { label, spinner: true, detail: "~3,790 posts in your archive." } : { label },
              )}
              active={2}
            />
          </Variant>
          <Variant label="failed" className={NARROW}>
            <ProgressSteps
              steps={IMPORT_STEPS.map((label, i) =>
                i === 3 ? { label, detail: "The import failed on our side." } : { label },
              )}
              active={3}
              failed
            />
          </Variant>
        </>
      ),
    },
  ],
};
