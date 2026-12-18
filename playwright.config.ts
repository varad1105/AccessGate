import { defineConfig } from "@playwright/test";

// The webServer starts docker compose with this environment, so run E2E in
// fast-expiry mode unless the caller explicitly overrides DAY_SECONDS.
if (!process.env.DAY_SECONDS) process.env.DAY_SECONDS = "5";

export default defineConfig({
  testDir: "./e2e",
  use: {
    baseURL: "http://127.0.0.1:8000",
    headless: true,
  },
  webServer: {
    command: "docker compose up --build",
    url: "http://127.0.0.1:8000/health",
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
  },
});
