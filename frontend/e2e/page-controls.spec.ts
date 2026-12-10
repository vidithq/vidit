import { expect, test, type Page } from "@playwright/test";

import { answerWith, grantSession, mockApi } from "./support/mockApi";
import { expectNoHorizontalOverflow } from "./support/narrowLayout";
import { runAtOneWidth } from "./support/wideViewport";

/**
 * `PageShell`'s `controls` slot: the view's segmented control sits under the
 * title, on the title's left edge, at the phone width and on a wide screen.
 */
async function expectUnderTitle(page: Page) {
  const group = page.getByRole("group", { name: "Assist mode" });
  await expect(group).toBeVisible();
  const title = page.getByRole("heading", { level: 1 });
  const [titleBox, groupBox] = [(await title.boundingBox())!, (await group.boundingBox())!];
  expect(groupBox.y, "the control sits under the title").toBeGreaterThanOrEqual(
    titleBox.y + titleBox.height,
  );
  expect(
    Math.abs(groupBox.x - titleBox.x),
    "the control starts on the title's edge",
  ).toBeLessThanOrEqual(1);
}

test.describe("assist controls", () => {
  test.beforeEach(async ({ context, page }) => {
    await grantSession(context);
    await mockApi(page);
    await answerWith(page, "/assist/config", {
      enabled: true,
      modes: ["geolocate", "prove"],
      quota: null,
    });
  });

  test("puts the segmented control under the title", async ({ page }) => {
    await page.goto("/assist");
    await expectUnderTitle(page);
    await expectNoHorizontalOverflow(page);
  });

  test("keeps the control under the title on a wide screen", async ({ page }) => {
    runAtOneWidth();
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto("/assist");
    await expectUnderTitle(page);
  });
});
