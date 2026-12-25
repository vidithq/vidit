import { expect, test } from "@playwright/test";

import { MEDIA_ORIGIN } from "./support/environment";
import { SIGNED_IN_USER } from "./support/fixtures";
import { answerWith, grantSession, mockApi } from "./support/mockApi";
import { expectNoHorizontalOverflow, expectReadableFieldText } from "./support/narrowLayout";

test.describe("assist", () => {
  test.beforeEach(async ({ context, page }) => {
    await grantSession(context);
    await mockApi(page);
    await answerWith(page, "/assist/config", {
      enabled: true,
      modes: ["geolocate", "prove"],
      quota: null,
    });
  });

  test("retries proof from an unverified location", async ({ page }) => {
    const run = {
      id: "original",
      author: { username: SIGNED_IN_USER.username },
      mode: "geolocate",
      status: "succeeded",
      outcome: "none",
      has_unverified_location: true,
      title: "Railway station",
      source_kind: "link",
      source_url: "https://example.com/footage",
      source_media: [],
      created_at: new Date().toISOString(),
      steps: [],
      result_summary: {
        text: "The station roof matches. Visual proof is incomplete.",
        candidates: [{ label: "Station", lat: 48.21, lng: 16.37 }],
        landmarks: [{ label: "Clock tower", lat: 48.211, lng: 16.371 }],
        proof_retry_until: new Date(Date.now() + 3600000).toISOString(),
      },
    };
    await answerWith(page, "/assist/runs/original", run);
    const retry = { ...run, id: "retry", status: "queued", outcome: null, result_summary: null };
    await answerWith(page, "/assist/runs/original/retry-proof", retry);
    await answerWith(page, "/assist/runs/retry", retry);
    await page.goto("/assist/original");
    await expect(page.getByText("Unverified", { exact: true }).first()).toBeVisible();
    await expect(page.getByText("Station", { exact: true })).toBeVisible();
    await expect(page.getByText("Clock tower")).toBeVisible();
    await expectNoHorizontalOverflow(page);
    await page.getByRole("button", { name: "Retry proof only" }).click();
    await expect(page).toHaveURL(/\/assist\/retry$/);
  });

  test("renders video shot selection without overflow on narrow screens", async ({ page }) => {
    const thumb =
      "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=";
    await answerWith(page, "/uploads/from-link", {
      id: "up-video-1",
      kind: "video",
      purpose: "source",
      sha256: "a".repeat(64),
      original_sha256: null,
      mime: "video/mp4",
      original_filename: "clip.mp4",
      storage_url: `${MEDIA_ORIGIN}/clip.mp4`,
      expires_at: "2027-01-01T00:00:00Z",
      post_media: ["video"],
      posted_at: null,
      post_text: null,
    });
    await answerWith(page, "/assist/shots", {
      duration_s: 12,
      shots: [
        { index: 1, start_s: 0, end_s: 4, duration_s: 4, thumbnail_url: thumb },
        { index: 2, start_s: 4, end_s: 8, duration_s: 4, thumbnail_url: thumb },
        { index: 3, start_s: 8, end_s: 12, duration_s: 4, thumbnail_url: thumb },
      ],
    });

    await page.goto("/assist");
    await page
      .getByLabel("X, Telegram, TikTok or Facebook post link")
      .fill("https://x.com/user/status/123456");
    await page.getByRole("button", { name: "Import" }).click();

    await expect(page.getByRole("button", { name: /Shot 1, 0:00 -> 0:04/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /Shot 2, 0:04 -> 0:08/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /Shot 3, 0:08 -> 0:12/ })).toBeVisible();
    // Dismiss the one-time contextual video shots walkthrough before interacting with the strip.
    const shotsTour = page.getByRole("region", { name: "Video shots walkthrough" });
    await expect(shotsTour).toBeVisible();
    await shotsTour.getByRole("button", { name: "Skip tour" }).click();
    await expect(shotsTour).toBeHidden();
    await expect(page.getByRole("heading", { name: /Select shots/ })).toBeVisible();
    await expect(page.getByText("0/3")).toBeVisible();
    const start = page.getByRole("button", { name: "Start geolocation" });
    await expect(start).toBeDisabled();
    await page.getByRole("button", { name: /Shot 2, 0:04 -> 0:08/ }).click();
    await expect(page.getByText("1/3")).toBeVisible();
    await expect(start).toBeEnabled();
    await page.getByRole("button", { name: "Clear", exact: true }).click();
    await page.getByRole("button", { name: "Select all", exact: true }).click();
    await expect(page.getByText("3/3")).toBeVisible();

    await expectNoHorizontalOverflow(page);
    await expectReadableFieldText(page);
  });
});
