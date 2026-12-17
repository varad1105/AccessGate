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
