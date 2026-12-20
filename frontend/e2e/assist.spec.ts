import { expect, test } from "@playwright/test";

import { MEDIA_ORIGIN } from "./support/environment";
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
    await page.getByLabel("Post or Vidit source link").fill("https://x.com/user/status/123456");
    await page.getByRole("button", { name: "Fetch media" }).click();

    await expect(page.getByRole("button", { name: /Shot 1, 0:00 -> 0:04/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /Shot 2, 0:04 -> 0:08/ })).toBeVisible();
    await expect(page.getByRole("button", { name: /Shot 3, 0:08 -> 0:12/ })).toBeVisible();
    await expect(page.getByText("Shots", { exact: true })).toBeVisible();
    await expect(page.getByText("3/3")).toBeVisible();

    await page.getByRole("button", { name: /Shot 2, 0:04 -> 0:08/ }).click();
    await expect(page.getByText("2/3")).toBeVisible();

    await page.getByRole("button", { name: "All", exact: true }).click();
    await expect(page.getByText("3/3")).toBeVisible();

    await expectNoHorizontalOverflow(page);
    await expectReadableFieldText(page);
  });
});
