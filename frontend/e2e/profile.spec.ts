import { expect, test } from "@playwright/test";

import type { SearchHit } from "@/types";
import { countLabel } from "@/lib/format";
import { ANALYST_PROFILE, SIGNED_IN_USER } from "./support/fixtures";
import { API_BASE_URL } from "./support/environment";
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

  test("opens the analyst’s full assist history from the five latest runs", async ({ page }) => {
    const { username, avatar_url } = ANALYST_PROFILE;
    const runs: SearchHit[] = Array.from({ length: 6 }, (_, index) => ({
      type: "assist",
      id: `33333333-3333-4333-8333-33333333333${index}`,
      author: { username, avatar_url },
      title: `Rail bridge approach ${index + 1}`,
      title_highlight: null,
      is_graphic: false,
      mode: "geolocate",
      has_unverified_location: false,
      status: "succeeded",
      outcome: "place",
      source_kind: "link",
      created_at: `2026-06-0${6 - index}T12:00:00Z`,
    }));
    await mockApi(page);
    await page.route(`${API_BASE_URL}/search?*`, (route) => {
      const params = new URL(route.request().url()).searchParams;
      const limit = Number(params.get("limit"));
      return route.fulfill({
        json: { hits: runs.slice(0, limit), total: runs.length, cursor: null, query: "" },
      });
    });

    await page.goto(`/profile/${username}`);
    const href = `/search?type=assist&author=${username}`;
    const seeAll = page.locator(`a[href="${href}"]`);
    await expectNarrowViewportLayout(page, seeAll);
    const runsSection = page.getByRole("region", { name: "Assist runs" });
    await expect(runsSection.getByRole("link", { name: /^Rail bridge approach/ })).toHaveCount(5);
    await seeAll.click();
    await expect(page).toHaveURL(href);
    await expectNarrowViewportLayout(page, page.getByRole("link", { name: "Rail bridge approach 6" }));
  });
});
