import { expect, test, type Page } from "@playwright/test";

import {
  ANALYST_ORGANIZATIONS,
  ANALYST_PROFILE,
  ANALYST_STATS,
  EVENT,
  EVENT_APPROVALS,
  EVENT_ID,
  EVENT_WITH_SOURCES,
  SIGNED_IN_ADMIN,
} from "./support/fixtures";
import { answerWith, grantSession, mockApi } from "./support/mockApi";
import {
  expectControlInsideViewport,
  expectNarrowViewportLayout,
  expectNoHorizontalOverflow,
} from "./support/narrowLayout";
import { swipeLeft } from "./support/touch";
import { runAtOneWidth } from "./support/wideViewport";

/**
 * Golden path 1: someone opens a shared event link and reads the record.
 *
 * Signed out, which is how a shared link arrives: `/events` is public in
 * `proxy.ts`, so no session cookie is granted here.
 */

/** Hides the Web Share API, so Share copies the link whatever the runner's Chrome offers. */
async function withoutWebShare(page: Page): Promise<void> {
  await page.addInitScript(() => {
    Object.defineProperty(Navigator.prototype, "share", { value: undefined, configurable: true });
  });
}

test.describe("shared event link", () => {
  test("holds the version, Share and Report over the title on a narrow column", async ({
    page,
    context,
  }) => {
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    await withoutWebShare(page);
    await mockApi(page);
    await page.goto(`/events/${EVENT_ID}`);

    await expect(page.getByRole("heading", { name: EVENT.title })).toBeVisible();

    // What a reader who followed a link acts on: passing the record on again.
    const share = page.getByRole("button", { name: "Share", exact: true });
    await expectNarrowViewportLayout(page, share);
    // On a phone the actions take the line over the title; the approvals stay under it.
    const titleBox = (await page.getByRole("heading", { level: 1 }).boundingBox())!;
    const approvalsBox = (await page.getByRole("region", { name: "Approvals" }).boundingBox())!;
    const shareBox = (await share.boundingBox())!;
    expect(shareBox.y + shareBox.height).toBeLessThanOrEqual(titleBox.y);
    expect(titleBox.y + titleBox.height).toBeLessThanOrEqual(approvalsBox.y);

    // A signed-out reader has no primary action, and the stamps stay under the actions row.
    await expect(page.getByRole("link", { name: /^Edit/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Approve\b/ })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "More actions" })).toHaveCount(0);

    // The version selector names the version on screen and lists the versions plus the history.
    await page.getByRole("button", { name: "v1: choose a version" }).click();
    const items = page.getByRole("menuitem");
    await expect(items).toHaveCount(2);
    await expect(items.nth(0)).toHaveAccessibleName("v1");
    await expect(items.nth(0)).toHaveAttribute("aria-current", "page");
    await expect(items.nth(1)).toHaveAccessibleName("History");
    await expectControlInsideViewport(page, page.getByRole("menuitem", { name: "History" }));
    await page.keyboard.press("Escape");

    // Share opens the combined link and OSA export popover on exportable events.
    await share.click();
    const shareDialog = page.getByRole("dialog", { name: "Share" });
    await expectControlInsideViewport(page, shareDialog.getByRole("button", { name: "Copy link" }));
    await expectControlInsideViewport(
      page,
      shareDialog.getByRole("button", { name: "Export OSA JSON (.osa.json)" }),
    );
    await shareDialog.getByRole("button", { name: "Copy link" }).click();
    await expect(page.getByRole("status").filter({ hasText: "Link copied" })).toHaveCount(1);
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
      `${new URL(page.url()).origin}/events/${EVENT_ID}`,
    );
    await page.keyboard.press("Escape");

    // Report sits directly in the header action bar and opens the report dialog.
    const report = page.getByRole("button", { name: "Report" });
    await expectNarrowViewportLayout(page, report);
    await report.click();
    await expectNarrowViewportLayout(page, page.getByRole("button", { name: "Send report" }));
  });

  // Approve sits in the Approvals section beside the stamps and Request approval.
  test("puts Approve in the Approvals section for a reader who may approve", async ({ page, context }) => {
    await grantSession(context);
    await mockApi(page);
    // Someone else's event, so the signed-in analyst may approve as themselves and as each of
    // their organizations: one Approve that opens the menu of them.
    await answerWith(page, `/events/${EVENT_ID}`, {
      ...EVENT,
      owner: { id: "33333333-3333-4333-8333-333333333333", username: "other", avatar_url: null },
    });
    await answerWith(page, `/events/${EVENT_ID}/approvals`, {
      items: [],
      viewer_can_approve: true,
      eligible_organizations: ANALYST_ORGANIZATIONS.map((m) => m.organization),
      viewer_can_request_approval: false,
    });
    await page.goto(`/events/${EVENT_ID}`);

    const row = page.getByRole("group", { name: "Event actions" });
    const approve = page
      .getByRole("region", { name: "Approvals" })
      .getByRole("button", { name: "Approve as…" });
    await expect(approve).toBeVisible();
    await expect(row.getByRole("button", { name: /^Approve\b/ })).toHaveCount(0);
    await expectNarrowViewportLayout(page, approve);
    await approve.click();
    await expect(page.getByRole("menu", { name: "Approve as" }).getByRole("menuitem")).toHaveCount(7);
    await expectNarrowViewportLayout(page, page.getByRole("menuitem").last());
  });

  test("stacks the approvals under the actions, before the sources", async ({ page }) => {
    await mockApi(page);
    await page.goto(`/events/${EVENT_ID}`);

    const approvals = page.getByRole("region", { name: "Approvals" });
    await expect(approvals.getByRole("list", { name: "Approved by" })).toBeVisible();
    const approvalsBox = await approvals.boundingBox();
    const mediaBox = await page.getByRole("heading", { name: "Sources" }).boundingBox();
    expect(approvalsBox!.y + approvalsBox!.height).toBeLessThanOrEqual(mediaBox!.y);

    const stamps = approvals.getByRole("list", { name: "Approved by" });
    const username = EVENT_APPROVALS[0].reviewer!.username;
    const first = stamps.getByRole("link", { name: new RegExp(`^${username} approved v`) });
    expect((await first.boundingBox())?.width).toBe(28);
    // The stamps wrap inside the side column.
    await expectNarrowViewportLayout(page, stamps.getByRole("link").last());
  });

  test("puts the actions top right, pinned while the page scrolls, the location level with the sources", async ({
    page,
  }) => {
    runAtOneWidth();
    await page.setViewportSize({ width: 1512, height: 900 });
    await mockApi(page);
    await page.goto(`/events/${EVENT_ID}`);

    const title = page.getByRole("heading", { level: 1 });
    const row = page.getByRole("group", { name: "Event actions" });
    await expect(row.getByRole("button", { name: "Share", exact: true })).toBeVisible();

    const titleBox = (await title.boundingBox())!;
    const rowBox = (await row.boundingBox())!;
    expect(rowBox.x).toBeGreaterThan(titleBox.x + titleBox.width / 2);
    expect(Math.abs(rowBox.y - titleBox.y)).toBeLessThan(12);
    const firstSource = (await page.getByRole("region", { name: "Source 1" }).boundingBox())!;
    const details = (await page.getByRole("heading", { name: "Details" }).boundingBox())!;
    const location = (await page.getByRole("heading", { name: "Location" }).boundingBox())!;
    const map = (await page.getByRole("heading", { name: "Location" }).locator("xpath=following-sibling::div[1]").boundingBox())!;
    // The row ends on the side column's right edge.
    expect(Math.abs(rowBox.x + rowBox.width - (map.x + map.width))).toBeLessThanOrEqual(1);
    // The map and the first source start level: the Location eyebrow takes the sources row's
    // 32px header height.
    expect(Math.abs(map.y - firstSource.y)).toBeLessThan(2);
    expect(details.x).toBe(location.x);
    expect(details.y).toBeGreaterThan(location.y);
    const reportBox = (await row.getByRole("button", { name: "Report" }).boundingBox())!;
    expect(reportBox.y).toBeLessThan(
      (await page.getByRole("region", { name: "Approvals" }).boundingBox())!.y,
    );

    // Scrolled to the end of a short window, the title goes and the row stays top right.
    await page.setViewportSize({ width: 1512, height: 420 });
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await expect(title).not.toBeInViewport();
    const pinned = (await row.boundingBox())!;
    expect(Math.abs(pinned.x - rowBox.x)).toBeLessThanOrEqual(1);
    expect(pinned.y).toBeGreaterThanOrEqual(0);
    await expect(row.getByRole("button", { name: "Report" })).toBeInViewport({ ratio: 1 });
  });
});

test.describe("event page on a phone", () => {
  test("reads in one column: actions, title, approvals, sources, proof, location, details", async ({
    page,
  }) => {
    await mockApi(page);
    await page.goto(`/events/${EVENT_ID}`);

    const approvals = page.getByRole("region", { name: "Approvals" });
    await expect(approvals.getByRole("list", { name: "Approved by" })).toBeVisible();
    const blocks = [
      page.getByRole("group", { name: "Event actions" }),
      page.getByRole("heading", { level: 1 }),
      approvals,
      page.getByRole("heading", { name: /^Sources/ }),
      page.getByRole("heading", { name: "Proof" }),
      page.getByRole("heading", { name: "Location" }),
      page.getByRole("heading", { name: "Details" }),
    ];
    const boxes = [];
    for (const block of blocks) boxes.push((await block.boundingBox())!);
    for (let i = 1; i < boxes.length; i++) {
      expect(boxes[i].y, `block ${i + 1} starts under block ${i}`).toBeGreaterThanOrEqual(
        boxes[i - 1].y + boxes[i - 1].height - 0.5,
      );
    }
    // One column: the side column's blocks start on the title's left edge, not beside it.
    const left = boxes[1].x;
    for (const box of boxes.slice(2)) {
      expect(Math.abs(box.x - left)).toBeLessThanOrEqual(1);
    }
    await expectNoHorizontalOverflow(page);
  });

  test("stacks a lone source's file above its rows, across the column", async ({ page }) => {
    await mockApi(page);
    await page.goto(`/events/${EVENT_ID}`);

    const card = page.getByRole("region", { name: "Source 1", exact: true });
    const file = card.locator("img").first();
    await expect(file).toBeVisible();
    const title = (await page.getByRole("heading", { level: 1 }).boundingBox())!;
    const cardBox = (await card.boundingBox())!;
    const fileBox = (await file.boundingBox())!;
    const firstRow = (await card.getByText("Role", { exact: true }).boundingBox())!;
    expect(Math.abs(cardBox.x - title.x)).toBeLessThanOrEqual(1);
    expect(Math.abs(cardBox.width - title.width)).toBeLessThanOrEqual(1);
    expect(fileBox.y + fileBox.height).toBeLessThanOrEqual(firstRow.y);
    // The file takes the card's width, less the lead's padding, rather than a column beside the rows.
    expect(fileBox.width).toBeGreaterThan(cardBox.width * 0.8);
    await expectNoHorizontalOverflow(page);
  });
});

test.describe("sources row on a touch screen", () => {
  test.use({ hasTouch: true });

  test("shows one card and a peek of the next, and moves by a swipe or the arrows", async ({
    page,
  }) => {
    await mockApi(page);
    await answerWith(page, `/events/${EVENT_ID}`, EVENT_WITH_SOURCES);
    await page.goto(`/events/${EVENT_ID}`);

    const row = page.getByRole("region", { name: "Sources", exact: true });
    const first = page.getByRole("region", { name: "Source 1", exact: true });
    const second = page.getByRole("region", { name: "Source 2", exact: true });
    await expect(page.getByText("1 of 4", { exact: true })).toBeVisible();
    const rowBox = (await row.boundingBox())!;
    const firstBox = (await first.boundingBox())!;
    const secondBox = (await second.boundingBox())!;
    const rowRight = rowBox.x + rowBox.width;
    expect(firstBox.width).toBeGreaterThan(rowBox.width * 0.8);
    expect(secondBox.x, "the next card peeks").toBeLessThan(rowRight);
    expect(secondBox.x + secondBox.width).toBeGreaterThan(rowRight);
    await expectNoHorizontalOverflow(page);

    // A swipe left scrolls the row by one card, which snaps to the row's edge.
    await swipeLeft(
      page,
      Math.round(rowBox.x + rowBox.width * 0.8),
      Math.round(firstBox.y + 40),
      Math.round(firstBox.width * 0.6),
    );
    await expect(page.getByText("2 of 4", { exact: true })).toBeVisible();
    await expect
      .poll(async () => Math.abs((await second.boundingBox())!.x - rowBox.x))
      .toBeLessThanOrEqual(1);

    // The arrows answer a tap and hold the 36px tap floor.
    const next = page.getByRole("button", { name: "Next source" });
    const previous = page.getByRole("button", { name: "Previous source" });
    for (const arrow of [next, previous]) {
      const box = (await arrow.boundingBox())!;
      expect(box.width).toBeGreaterThanOrEqual(36);
      expect(box.height).toBeGreaterThanOrEqual(36);
    }
    await next.tap();
    await expect(page.getByText("3 of 4", { exact: true })).toBeVisible();
    await previous.tap();
    await expect(page.getByText("2 of 4", { exact: true })).toBeVisible();
    await expectNoHorizontalOverflow(page);
  });
});

test.describe("approval stamps on a touch screen", () => {
  test.use({ hasTouch: true });

  test("shows a stamp's label on the first tap and gives a site admin's delete a 36px target", async ({
    context,
    page,
  }) => {
    await grantSession(context);
    await mockApi(page);
    await answerWith(page, "/auth/me", SIGNED_IN_ADMIN);
    const username = EVENT_APPROVALS[0].reviewer!.username;
    // The profile the second tap opens.
    await answerWith(page, `/users/${username}`, { ...ANALYST_PROFILE, username });
    await answerWith(page, `/users/${username}/stats`, ANALYST_STATS);
    await answerWith(page, `/users/${username}/cases`, []);
    await answerWith(page, `/users/${username}/sources`, []);
    await page.goto(`/events/${EVENT_ID}`);

    const stamps = page.getByRole("list", { name: "Approved by" });
    const first = stamps.getByRole("link", { name: new RegExp(`^${username} approved v`) });
    const neighbour = stamps.getByRole("link").nth(1);
    const remove = stamps.getByRole("button", { name: `Delete approval by ${username}` });
    await expect(remove).toBeVisible();

    // What sits under a point: the delete control, a stamp's link, or neither.
    const hit = (x: number, y: number) =>
      page.evaluate(
        ([px, py]) =>
          document
            .elementFromPoint(px, py)
            ?.closest("a, button")
            ?.getAttribute("aria-label") ?? null,
        [x, y],
      );
    const disc = (await remove.boundingBox())!;
    expect(disc.width).toBe(20);
    // The target is a 36px square up and right of the 20px disc, from 6px into it.
    const label = `Delete approval by ${username}`;
    expect(await hit(disc.x + 7, disc.y - 15)).toBe(label);
    expect(await hit(disc.x + 41, disc.y - 15)).toBe(label);
    expect(await hit(disc.x + 41, disc.y + 19)).toBe(label);
    expect(await hit(disc.x + 7, disc.y + 19)).toBe(label);
    // The pictures stay their links: this one's centre and its neighbour's.
    const firstBox = (await first.boundingBox())!;
    const neighbourBox = (await neighbour.boundingBox())!;
    expect(await hit(firstBox.x + 10, firstBox.y + firstBox.height / 2)).toBe(
      await first.getAttribute("aria-label"),
    );
    expect(
      await hit(neighbourBox.x + neighbourBox.width / 2, neighbourBox.y + neighbourBox.height / 2),
    ).toBe(await neighbour.getAttribute("aria-label"));
    await expectNoHorizontalOverflow(page);

    // The first tap shows who approved which version when; the second follows the link.
    await first.tap();
    await expect(page.getByText(new RegExp(`^${username} approved v1 on `))).toBeVisible();
    expect(new URL(page.url()).pathname).toBe(`/events/${EVENT_ID}`);
    await first.tap();
    await expect(page).toHaveURL(new RegExp(`/profile/${username}$`));
  });
});

