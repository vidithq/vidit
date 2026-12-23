import { expect, test } from "@playwright/test";

import { SIGNED_IN_ADMIN } from "./support/fixtures";
import { answerWith, grantSession, mockApi } from "./support/mockApi";
import { expectControlInsideViewport, expectNoHorizontalOverflow } from "./support/narrowLayout";

const INVITE_CODE = {
  id: "c1",
  code: "abcdef123456",
  status: "active",
  sponsor: null,
  redeemer: null,
  used_at: null,
  expires_at: null,
  created_at: "2026-10-01T00:00:00Z",
  x_handle: null,
  can_revoke: true,
  can_delete: true,
};

const OVERVIEW = {
  window_days: 30,
  total_users: 14,
  active_users: 9,
  new_users: 3,
  prev_new_users: 2,
  total_geolocated_events: 120,
  period_geolocated_events: 18,
  prev_period_geolocated_events: 15,
  total_draft_events: 7,
  period_draft_events: 4,
  prev_period_draft_events: 3,
  period_closed_drafts: 1,
  total_cases: 6,
  period_cases: 2,
  total_sites: 5,
  period_sites: 1,
  total_sources: 44,
  period_sources: 9,
  prev_period_sources: 7,
  draft_sources: 3,
  total_approvals: 22,
  period_approvals: 5,
  prev_period_approvals: 4,
  period_bot_mentions: 7,
  prev_period_bot_mentions: 5,
  period_bot_events_created: 5,
  period_bot_unique_analysts: 2,
  open_reports: 0,
  total_reports: 2,
  active_invite_codes: 2,
  redeemed_invite_codes: 10,
  analysts_with_geolocations: 8,
  daily_activity: [
    {
      date: "2026-10-01",
      geolocated_events: 2,
      draft_events: 1,
      assist_runs: 3,
      new_users: 0,
      new_sources: 2,
      bot_mentions: 2,
      x_bot_mentions: 1,
      bluesky_bot_mentions: 1,
    },
    {
      date: "2026-10-02",
      geolocated_events: 3,
      draft_events: 0,
      assist_runs: 2,
      new_users: 1,
      new_sources: 1,
      bot_mentions: 1,
      x_bot_mentions: 1,
      bluesky_bot_mentions: 0,
    },
  ],
  events_by_origin: [
    { key: "manual", count: 12 },
    { key: "assist", count: 6 },
  ],
  bot_outcomes: [{ key: "created", count: 5 }],
  top_bot_analysts: [{ handle: "analyst", platform: "x", mention_count: 4, events_created: 3 }],
  sources_by_capture_device: [{ key: "drone", count: 5 }],
  pipelines: {
    x_bot_queued: 0,
    x_bot_done_window: 5,
    x_bot_failed_window: 0,
    x_bot_last_polled_at: "2026-10-02T10:00:00Z",
    bluesky_bot_queued: 0,
    bluesky_bot_done_window: 2,
    bluesky_bot_failed_window: 0,
    bluesky_bot_last_polled_at: "2026-10-02T10:00:00Z",
    archive_imports_active: 0,
    archive_imports_done_window: 1,
    archive_imports_failed_window: 0,
  },
  detection_stats: {
    machine_rejected: 0,
    machine_total: 0,
    pending: 0,
    pending_missing_proof_image: 0,
    pending_missing_source_media: 0,
    pending_missing_source_url: 0,
    reject_rate: 0,
  },
};

const ASSIST_STATS = {
  enabled: true,
  allowed_usernames: [],
  daily_geolocate_limit: 5,
  daily_prove_limit: 10,
  monthly_budget_usd: 300,
  budget_exhausted: false,
  active_runs: 0,
  today_geolocate_runs: 1,
  today_prove_runs: 0,
  today_spend_usd: 0.9,
  month_total_runs: 8,
  month_geolocate_runs: 6,
  month_prove_runs: 2,
  month_place_runs: 5,
  month_area_runs: 2,
  month_none_runs: 0,
  month_failed_runs: 1,
  month_cancelled_runs: 0,
  month_spend_usd: 7.5,
  month_avg_cost_usd: 0.94,
  month_projected_spend_usd: 22.5,
  window_days: 30,
  period_total_runs: 8,
  period_geolocate_runs: 6,
  period_prove_runs: 2,
  period_place_runs: 5,
  period_area_runs: 2,
  period_none_runs: 0,
  period_failed_runs: 1,
  period_cancelled_runs: 0,
  period_published_runs: 3,
  period_spend_usd: 7.5,
  period_avg_cost_usd: 0.94,
  period_cost_per_place_usd: 1.5,
  period_place_avg_cost_usd: 0.9,
  period_avg_duration_s: 61,
  period_median_duration_s: 55,
  period_p90_duration_s: 95,
  period_place_rate: 0.625,
  period_failure_rate: 0.125,
  prev_period_total_runs: 6,
  prev_period_spend_usd: 6.6,
  prev_period_avg_cost_usd: 1.1,
  prev_period_cost_per_place_usd: 2.2,
  prev_period_median_duration_s: 68,
  prev_period_place_rate: 0.5,
  prev_period_failure_rate: 0.1667,
  daily_series: [
    {
      date: "2026-10-01",
      total_runs: 3,
      place_runs: 2,
      area_runs: 1,
      none_runs: 0,
      failed_runs: 0,
      cancelled_runs: 0,
      spend_usd: 2.8,
      avg_cost_usd: 0.93,
      avg_duration_s: 55,
    },
  ],
  top_analysts: [
    {
      username: "analyst",
      run_count: 5,
      geolocate_runs: 4,
      prove_runs: 1,
      place_runs: 4,
      failed_runs: 0,
      published_runs: 3,
      spend_usd: 4.7,
      avg_duration_s: 52,
    },
  ],
  by_source_kind: [{ key: "link", count: 8 }],
  top_errors: [],
  recent_runs: [],
};

/**
 * The admin console on a phone: checks all tabs fit without horizontal overflow and that the
 * invite table's action menu stays inside the viewport.
 */
test.describe("admin", () => {
  test("renders overview, assist, and opens an invite row's menu on a narrow column", async ({
    context,
    page,
  }) => {
    await grantSession(context);
    await mockApi(page);
    await answerWith(page, "/auth/me", SIGNED_IN_ADMIN);
    await answerWith(page, "/admin/overview", OVERVIEW);
    await answerWith(page, "/admin/assist-stats", ASSIST_STATS);
    await answerWith(page, "/admin/assist-runs", []);
    await answerWith(page, "/admin/audit-log", []);
    await answerWith(page, "/admin/invite-codes", [INVITE_CODE]);
    await answerWith(page, "/admin/reports", { items: [], total: 0, page: 1, per_page: 20 });

    await page.goto("/admin");
    await expect(page.getByText("Daily publishing & intake (30d)")).toBeVisible();
    await expectNoHorizontalOverflow(page);

    const tabs = page.getByRole("group", { name: "Admin sections" });
    await tabs.getByRole("button", { name: "Assist", exact: true }).click();
    await expect(page.getByText("Spend trajectory (30d)")).toBeVisible();
    await expectNoHorizontalOverflow(page);

    await tabs.getByRole("button", { name: "Analysts", exact: true }).click();
    const trigger = page.getByRole("button", { name: "More actions for abcdef" });
    await expect(trigger).toBeVisible();
    await expectNoHorizontalOverflow(page);

    await trigger.scrollIntoViewIfNeeded();
    await trigger.click();
    const revoke = page.getByRole("menuitem", { name: "Revoke" });
    await expect(revoke).toBeVisible();
    const box = page.getByRole("table").locator("..");
    expect(await box.evaluate((el) => el.scrollHeight - el.clientHeight)).toBe(0);
    await expectControlInsideViewport(page, revoke);
    const item = (await revoke.boundingBox())!;
    const hit = await page.evaluate(
      ([x, y]) => document.elementFromPoint(x, y)?.closest('[role="menuitem"]')?.textContent,
      [item.x + item.width / 2, item.y + item.height / 2],
    );
    expect(hit).toBe("Revoke");

    await revoke.click();
    const dialog = page.getByRole("dialog");
    await expectControlInsideViewport(page, dialog.getByRole("button", { name: "Revoke" }));
    await dialog.getByRole("button", { name: "Cancel" }).click();
    await expect(dialog).toBeHidden();
  });

  test("resets an analyst's daily Assist limits from the Analysts tab", async ({
    context,
    page,
  }) => {
    await grantSession(context);
    await mockApi(page);
    await answerWith(page, "/auth/me", SIGNED_IN_ADMIN);
    await answerWith(page, "/admin/overview", OVERVIEW);
    await answerWith(page, "/admin/assist-stats", ASSIST_STATS);
    await answerWith(page, "/admin/invite-codes", []);
    await answerWith(page, "/admin/users", [
      {
        id: "u1",
        username: "analyst",
        email: "analyst@example.org",
        is_admin: false,
        x_handle: null,
        bluesky_handle: null,
        bluesky_did: null,
        is_invite_minting_enabled: true,
        assist_quota: {
          geolocate_used: 2,
          geolocate_limit: 2,
          prove_used: 1,
          prove_limit: 10,
        },
        sponsor: null,
        created_at: "2026-10-01T00:00:00Z",
      },
    ]);
    await answerWith(page, "/admin/users/u1/assist-quota/reset", {
      user_id: "u1",
      username: "analyst",
      geolocate_cleared: 2,
      prove_cleared: 1,
      reset_at: "2026-10-21T12:00:00Z",
    });

    await page.goto("/admin?tab=analysts");
    const search = page.getByLabel("Find an analyst (username or email)");
    await search.fill("analyst");
    await page.getByRole("option", { name: /^analyst/ }).click();

    await expect(page.getByText("Assist daily limits")).toBeVisible();
    await expect(page.getByText("Limit reached")).toBeVisible();
    await expect(page.getByText("Geolocate 2/2 · Prove 1/10 today (UTC)")).toBeVisible();
    await expectNoHorizontalOverflow(page);

    const resetButton = page.getByRole("button", { name: "Reset" });
    await expectControlInsideViewport(page, resetButton);
    await resetButton.click();

    const dialog = page.getByRole("dialog");
    const confirm = dialog.getByRole("button", { name: "Reset limits" });
    await expectControlInsideViewport(page, confirm);
    await confirm.click();

    await expect(
      page.getByText("Cleared 2 geolocate runs and 1 prove run from today's Assist quota."),
    ).toBeVisible();
    await expect(page.getByText("Geolocate 0/2 · Prove 0/10 today (UTC)")).toBeVisible();
    await expectNoHorizontalOverflow(page);
  });
});
