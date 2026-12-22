import { expect, test } from "@playwright/test";

function pendingRequest(index: number) {
  return {
    id: `00000000-0000-4000-8000-${String(index).padStart(12, "0")}`,
    dataset_id: `n${String(index).padStart(4, "0")}`,
    dataset_name: `dataset_${String(index).padStart(4, "0")}`,
    dataset_layer: "source",
    dataset_sensitivity: "internal",
    consumer_id: "c1",
    consumer_name: "Consumer 1",
    purpose: "Operational reporting and analysis request",
    requested_days: index === 1 ? 5 : 20,
    granted_days: null,
    status: "pending",
    decided_by: null,
    decided_by_name: null,
    decided_at: null,
    expires_at: null,
    created_at: new Date().toISOString(),
    version: 1,
  };
}

async function signInAsOwner(page: import("@playwright/test").Page) {
  await page.goto("/login");
  await page.getByLabel("Username").fill("anna");
  await page.getByLabel("Password").fill("AccessGateDemo123!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/inbox$/);
}

test("redirects an owner to the inbox after login", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Username").fill("anna");
  await page.getByLabel("Password").fill("AccessGateDemo123!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/inbox$/);
  await expect(page.getByRole("heading", { name: "Request inbox" })).toBeVisible();
});

test("redirects an owner to the inbox and guards consumer routes", async ({ page, request }) => {
  const health = await request.get("/health");
  expect(health.ok()).toBeTruthy();
  await page.goto("/my-requests");
  await expect(page.getByRole("heading", { name: "Sign in to your workspace." })).toBeVisible();
  await page.getByLabel("Username").fill("anna");
  await page.getByLabel("Password").fill("AccessGateDemo123!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/my-requests$/);
  await expect(page.getByRole("heading", { name: "Not allowed" })).toBeVisible();
});

test("consumer filters the catalog and gets inline request validation", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Username").fill("c1");
  await page.getByLabel("Password").fill("AccessGateDemo123!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/datasets$/);

  const search = page.getByRole("textbox", { name: "Search datasets" });
  await search.fill("customer_source_00");
  await expect(page.locator(".dataset-card")).toHaveCount(2);
  await search.fill("");
  await page.getByRole("button", { name: "personal" }).click();
  await expect(page.locator(".sensitivity-badge").first()).toHaveText("personal");

  await page.getByRole("button", { name: /Request access/ }).first().click();
  await page.getByLabel("Purpose").fill("Short purpose");
  await page.getByRole("button", { name: "Submit request" }).click();
  await expect(page.getByText("Enter at least 20 characters.")).toBeVisible();
  await page.getByRole("spinbutton", { name: "Duration" }).fill("91");
  await page.getByRole("spinbutton", { name: "Duration" }).press("Tab");
  await expect(page.getByText("Choose a whole number from 1 to 90 days.")).toBeVisible();
});

test("consumer visiting audit sees the not allowed page", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Username").fill("c1");
  await page.getByLabel("Password").fill("AccessGateDemo123!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/datasets$/);
  await page.goto("/audit");
  await expect(page.getByRole("heading", { name: "Not allowed" })).toBeVisible();
});

test("auditor filters the timeline in the URL and exports CSV", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Username").fill("aud");
  await page.getByLabel("Password").fill("AccessGateDemo123!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/audit$/);
  await expect(page.getByRole("heading", { name: "Audit log" })).toBeVisible();

  await page.getByLabel("Actor").fill("anna");
  await page.getByLabel("From state").selectOption("pending");
  await page.getByLabel("To state").selectOption("approved");
  await page.getByLabel("Dataset").fill("n0008");
  await expect(page).toHaveURL(/actor=anna/);
  await expect(page).toHaveURL(/from_state=pending/);
  await expect(page).toHaveURL(/to_state=approved/);
  await expect(page).toHaveURL(/dataset=n0008/);

  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export CSV" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("audit.csv");
});

test("bulk inbox reconciles each result and keeps failed rows selected", async ({ page }) => {
  const rows = [pendingRequest(1), pendingRequest(2), pendingRequest(3)];
  await page.route("**/api/requests?*", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname !== "/api/requests") return route.continue();
    const status = url.searchParams.get("status") ?? "pending";
    const items = rows.filter((row) => row.status === status);
    await route.fulfill({ json: { items, total: items.length, page: 1, page_size: 50 } });
  });
  await page.route("**/api/requests/bulk-decision", async (route) => {
    rows[0] = { ...rows[0], status: "approved", granted_days: 5, decided_by_name: "Anna" };
    rows[1] = { ...rows[1], status: "approved", granted_days: 5, decided_by_name: "Ben" };
    await route.fulfill({ json: [
      { id: rows[0].id, ok: true, status: "approved", granted_days: 5, error: null },
      {
        id: rows[1].id,
        ok: false,
        status: null,
        granted_days: null,
        error: {
          code: "ALREADY_DECIDED",
          message: "Request has already been decided",
          details: {
            status: "approved",
            decided_by_name: "Ben",
            decided_at: new Date(Date.now() - 12_000).toISOString(),
            granted_days: 5,
            reason: "Reviewed separately",
          },
        },
      },
      { id: rows[2].id, ok: false, status: null, granted_days: null, error: { code: "FORBIDDEN", message: "You are not an owner of this dataset", details: null } },
    ] });
  });

  await signInAsOwner(page);
  await expect(page.locator(".owner-request-card")).toHaveCount(3);
  await page.getByRole("checkbox", { name: "Select all pending requests on this page" }).check();
  await expect(page.getByText("3 selected / max 50", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Approve", exact: true }).click();
  await page.getByLabel("Granted days (optional)").fill("10");
  await page.getByRole("button", { name: "Approve selected" }).click();

  await expect(page.getByRole("heading", { name: "Results" })).toBeFocused();
  await expect(page.getByText("1 succeeded")).toBeVisible();
  await expect(page.getByText("2 failed")).toBeVisible();
  await expect(page.getByText(/Approved by ben .* ago for 5 days/)).toBeVisible();
  await expect(page.getByText("You are not an owner of this dataset")).toBeVisible();
  await page.getByRole("button", { name: "Return to inbox" }).click();

  await expect(page.locator(".owner-request-card")).toHaveCount(1);
  await expect(page.getByText("2 selected / max 50", { exact: true })).toBeVisible();
  await expect(page.getByRole("checkbox", { name: /Select request for dataset_0003/ })).toBeChecked();
});

test("select all stops at 50 and disables additional requests", async ({ page }) => {
  const rows = Array.from({ length: 51 }, (_, index) => pendingRequest(index + 1));
  await page.route("**/api/requests?*", async (route) => {
    if (new URL(route.request().url()).pathname === "/api/requests") {
      await route.fulfill({ json: { items: rows, total: rows.length, page: 1, page_size: 50 } });
      return;
    }
    await route.continue();
  });
  await signInAsOwner(page);
  await page.getByRole("checkbox", { name: "Select all pending requests on this page" }).click();
  await expect(page.getByText("50 selected / max 50", { exact: true })).toBeVisible();
  await expect(page.getByText("Max 50 requests can be selected.")).toBeVisible();
  await expect(page.getByRole("checkbox", { name: /Select request for dataset_0051/ })).toBeDisabled();
});

test("lineage restores a node from the URL and supports stress mode", async ({ page }) => {
  await page.goto("/login");
  await page.getByLabel("Username").fill("aud");
  await page.getByLabel("Password").fill("AccessGateDemo123!");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/audit$/);

  await page.goto("/lineage?node=n0042");
  await expect(page.locator(".lineage-selected-heading h2")).toHaveText("inventory_raw_012");
  await expect(page).toHaveURL(/\/lineage\?node=n0042$/);

  await page.goto("/lineage?stress=1000");
  await expect(page.locator(".lineage-total")).toContainText("1000 nodes");
});
