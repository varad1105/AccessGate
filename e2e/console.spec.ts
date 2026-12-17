import { expect, test } from "@playwright/test";

test("serves the AccessGate console and health endpoint", async ({ page, request }) => {
  const health = await request.get("/health");
  expect(health.ok()).toBeTruthy();
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Access, with intent." })).toBeVisible();
});
