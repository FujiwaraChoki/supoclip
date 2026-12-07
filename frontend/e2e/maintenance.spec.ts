import { expect, test } from "@playwright/test";
import type { ManagedMaintenanceWindow } from "../src/lib/maintenance";

const inTwoDays = new Date(Date.now() + 26 * 60 * 60 * 1000);
inTwoDays.setUTCMinutes(0, 0, 0);
const window: ManagedMaintenanceWindow = {
  id: "server-updates", title: "Scheduled maintenance: server updates",
  description: "SupoClip will be briefly unavailable while we update our servers. Clips that are already rendering finish first.",
  startsAt: inTwoDays.toISOString(), endsAt: new Date(inTwoDays.getTime() + 60 * 60 * 1000).toISOString(),
  isPublished: true, hostedOnly: false,
};

async function signIn(page: import("@playwright/test").Page, isAdmin = false) {
  await page.route("**/api/auth/get-session**", route => route.fulfill({ json: {
    session: { id: "session", userId: "maintenance-user", expiresAt: "2099-01-01T00:00:00Z" },
    user: { id: "maintenance-user", name: "Alex", email: "alex@example.com", emailVerified: true, is_admin: isAdmin },
  } }));
  await page.route("**/api/tasks/billing-summary", route => route.fulfill({ json: { monetization_enabled: false } }));
  await page.route(/\/api\/tasks\/?(\?.*)?$/, route => route.fulfill({ json: { tasks: [] } }));
  await page.route("**/api/announcements", route => route.fulfill({ json: { announcements: [] } }));
}

test("the app announces upcoming maintenance on desktop and mobile without covering the navigation", async ({ page }) => {
  await signIn(page);
  await page.route("**/api/maintenance", route => route.fulfill({ json: { windows: [window] } }));
  await page.goto("/list");
  const banner = page.getByRole("status", { name: "Scheduled maintenance" });
  await expect(banner).toContainText("Scheduled maintenance:");
  await expect(banner).toContainText("(Zurich time)");
  await expect(banner.getByRole("link", { name: "View status page" })).toHaveAttribute("href", "/status");
  await page.screenshot({ animations: "disabled", path: "test-results/maintenance-app-desktop.png" });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(banner).toBeVisible();
  await expect(page.getByRole("navigation", { name: "Mobile navigation" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= globalThis.innerWidth)).toBe(true);
  await page.screenshot({ animations: "disabled", path: "test-results/maintenance-app-mobile.png" });
});

test("admins schedule, hide and delete a window", async ({ page }) => {
  let items: ManagedMaintenanceWindow[] = [];
  await signIn(page, true);
  await page.route("**/api/maintenance", route => route.fulfill({ json: { windows: items.filter(item => item.isPublished) } }));
  await page.route("**/api/admin/maintenance", route => {
    if (route.request().method() === "POST") {
      const item = { ...route.request().postDataJSON(), id: "database-id" } as ManagedMaintenanceWindow;
      items.push(item);
      return route.fulfill({ status: 201, json: { window: item } });
    }
    return route.fulfill({ json: { windows: items } });
  });
  await page.route("**/api/admin/maintenance/*", route => {
    if (route.request().method() === "DELETE") {
      items = [];
      return route.fulfill({ json: { success: true } });
    }
    const body = route.request().postDataJSON() as ManagedMaintenanceWindow;
    items = items.map(item => ({ ...item, ...body }));
    return route.fulfill({ json: { success: true } });
  });
  await page.goto("/admin/maintenance");
  await page.getByRole("button", { name: "New maintenance window", exact: true }).click();
  await page.getByLabel("Title", { exact: true }).fill("Server updates");
  await page.getByLabel("What users should know", { exact: true }).fill("SupoClip will be briefly unavailable.");
  await page.getByLabel("Show in the app and on the status page").check();
  await page.getByRole("button", { name: "Save and publish", exact: true }).click();
  await expect(page.getByText("Scheduled", { exact: true })).toBeVisible();
  await expect(page.getByRole("status", { name: "Scheduled maintenance" })).toBeVisible();
  await page.screenshot({ animations: "disabled", path: "test-results/maintenance-admin.png" });
  await page.getByRole("button", { name: "Hide", exact: true }).click();
  await expect(page.getByText("Draft", { exact: true })).toBeVisible();
  await expect(page.getByRole("status", { name: "Scheduled maintenance" })).toHaveCount(0);
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await page.getByRole("button", { name: "Delete permanently", exact: true }).click();
  await expect(page.getByText("No maintenance windows yet.")).toBeVisible();
});
