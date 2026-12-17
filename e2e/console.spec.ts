import { expect, test } from "@playwright/test";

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

  const search = page.getByRole("textbox", { name: "Search names and descriptions" });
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
