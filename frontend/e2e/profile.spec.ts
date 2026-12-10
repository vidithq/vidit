import { expect, test } from "@playwright/test";

import { countLabel } from "@/lib/format";
import { ANALYST_PROFILE, SIGNED_IN_USER } from "./support/fixtures";
import { mockApi } from "./support/mockApi";
import { expectNarrowViewportLayout } from "./support/narrowLayout";

/**
 * An analyst's profile as a visitor reads it: bio, follower line and Insights on a narrow column.
 */
test.describe("profile", () => {
  test("reads on a narrow column", async ({ page }) => {
    await mockApi(page);
    await page.goto(`/profile/${SIGNED_IN_USER.username}`);

    const followers = page.getByRole("button", {
      name: countLabel(ANALYST_PROFILE.followers_count, "follower"),
    });
    await expectNarrowViewportLayout(page, followers);
    await expect(page.getByRole("heading", { name: "Insights" })).toBeVisible();
  });
});
