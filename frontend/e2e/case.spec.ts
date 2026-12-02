import { expect, test } from "@playwright/test";

import {
  COLLECTED_EVENT,
  CASE,
  CASE_ID,
} from "./support/fixtures";
import { grantSession, mockApi } from "./support/mockApi";
import {
  expectControlInsideViewport,
  expectNarrowViewportLayout,
  expectNoHorizontalOverflow,
} from "./support/narrowLayout";

/**
 * A case page, read by its owner.
 *
 * The owner rather than a visitor, because the header carries a long title plus
 * the owner's Edit and Share controls. `/cases` is public in `proxy.ts`, so the
 * session cookie is granted for the owner controls rather than for access, and
 * a visitor reads the report form.
 */
test.describe("case page", () => {
  test("the header stays inside the column", async ({ context, page }) => {
    await grantSession(context);
    await mockApi(page);
    await page.goto(`/cases/${CASE_ID}`);

    const heading = page.getByRole("heading", { name: CASE.title });
    await expect(heading).toBeVisible();

    // The header holds the long title beside the owner's action cluster, so
    // what is measured is whether anything in it runs wider than the column.
    const overflow = await heading.evaluate((el) => {
      const frame = el.closest("header");
      if (!frame) throw new Error("the heading is not in the page header");
      return frame.scrollWidth - frame.clientWidth;
    });

    expect(overflow, "the header runs past the column").toBeLessThanOrEqual(1);
  });

  test("keeps the owner's controls inside the column, with no delete or report flag", async ({ context, page }) => {
    await grantSession(context);
    await mockApi(page);
    await page.goto(`/cases/${CASE_ID}`);

    await expect(
      page.getByRole("heading", { name: CASE.title }),
    ).toBeVisible();

    await expectControlInsideViewport(
      page,
      page.getByRole("link", { name: "Edit this case" }),
    );
    await expectControlInsideViewport(
      page,
      page.getByRole("button", { name: "Share" }),
    );

    await expect(page.getByRole("button", { name: "Delete this case" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Report", exact: true })).toHaveCount(0);
  });

  test("opens the report form inside the column for a visitor", async ({ page }) => {
    await mockApi(page);
    await page.goto(`/cases/${CASE_ID}`);

    // The flag opens a dialog holding a select and a textarea, the only form
    // this reading page ever shows: both have to render at the size that
    // keeps mobile Safari from zooming the column in on focus.
    await page.getByRole("button", { name: "Report" }).click();
    await expect(
      page.getByRole("heading", { name: "Report this case" }),
    ).toBeVisible();
    await expectNarrowViewportLayout(
      page,
      page.getByRole("button", { name: "Send report" }),
    );
  });
});

/**
 * The same page read by a visitor, for the Events list and Coverage map.
 */
test.describe("case coverage", () => {
  test("lists direct event links alongside the coverage map on a narrow column", async ({ page }) => {
    await mockApi(page);
    await page.goto(`/cases/${CASE_ID}`);

    await expect(
      page.getByRole("heading", { name: CASE.title }),
    ).toBeVisible();

    await expect(page.getByRole("heading", { name: "Events (2)" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Coverage" })).toBeVisible();
    const firstEvent = page.getByRole("link", { name: COLLECTED_EVENT.title });
    await expect(firstEvent).toBeVisible();
    await expect(firstEvent).toHaveAttribute("href", `/events/${COLLECTED_EVENT.id}`);
    await expect(page.getByRole("button", { name: "Next" })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Previous" })).toHaveCount(0);
    await expectNoHorizontalOverflow(page);
  });
});

/**
 * The create page, which is the same form before there is a case.
 *
 * Two text fields, then the Events section with its Add event popover search
 * and the held events list, then Coverage and Details in the side column.
 */
test.describe("case create page", () => {
  test("fits the form and its add event popover on a narrow column", async ({
    context,
    page,
  }) => {
    await grantSession(context);
    await mockApi(page);
    await page.goto("/cases/new");

    await expect(
      page.getByRole("heading", { name: "New case" }),
    ).toBeVisible();

    await expect(
      page.getByRole("heading", { name: "Events", exact: true }),
    ).toBeVisible();
    await expect(page.getByText("No events in this case yet.")).toBeVisible();

    // The Add event popover holds the search field, whose list opens with rows
    // that must stay inside the column beside their date and badge.
    await page.getByRole("button", { name: "Add event" }).click();
    const field = page.getByRole("combobox", { name: "Add events" });
    await expect(field).toHaveAttribute("placeholder", "Search your events");
    await expectControlInsideViewport(page, page.getByRole("option").first());
    await page.keyboard.press("Escape");

    await expectNarrowViewportLayout(
      page,
      page.getByRole("button", { name: "Publish case" }),
    );
  });
});

/**
 * The owner's edit page for that case.
 *
 * It is the same form over a case that exists: the title field, the
 * description editor, the picker holding what the case holds, and Cancel, Publish changes,
 * and Delete pinned in the page's actions above all three cards, which is the
 * shape that breaks on a phone when a field is laid out narrower than the
 * column or renders under the 16px mobile Safari zooms on. The owner is the
 * only reader it has.
 */
test.describe("case edit page", () => {
  test("fits the form on a narrow column", async ({ context, page }) => {
    await grantSession(context);
    await mockApi(page);
    await page.goto(`/cases/${CASE_ID}/edit`);

    // The page names the case it edits under its own heading.
    await expect(
      page.getByRole("heading", { name: "Edit case" }),
    ).toBeVisible();
    await expect(page.getByLabel("Title", { exact: true })).toHaveValue(CASE.title);

    // The publish is what the reader came here to press, and the fields above it,
    // the two text ones and the add block's search box, are what the shared
    // checks measure.
    await expectNarrowViewportLayout(
      page,
      page.getByRole("button", { name: "Publish changes" }),
    );

    // Cancel and Delete sit beside Publish changes in the page's sticky actions.
    await expectControlInsideViewport(
      page,
      page.getByRole("button", { name: "Cancel" }),
    );
    await expectControlInsideViewport(
      page,
      page.getByRole("button", { name: "Delete this case" }),
    );

    // What the case holds is a vertical list under the add block, each row's remove
    // control at its right edge, inside the column.
    const held = page.getByRole("list", { name: "Events in this case" });
    await expect(held.getByRole("listitem").first()).toBeVisible();
    await expectControlInsideViewport(
      page,
      held.getByRole("button", { name: /^Remove / }).first(),
    );
  });
});
