import { defineConfig, devices } from "@playwright/test";

const BACKEND_PORT = process.env.E2E_BACKEND_PORT || "8001";
const FRONTEND_PORT = process.env.E2E_FRONTEND_PORT || "3000";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  expect: {
    timeout: 15_000,
  },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: `http://127.0.0.1:${FRONTEND_PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
    },
  ],
  webServer: [
    {
      command: `..\\.venv\\Scripts\\python.exe ..\\scripts\\e2e_backend.py`,
      url: `http://127.0.0.1:${BACKEND_PORT}/api/health`,
      reuseExistingServer: false,
      timeout: 30_000,
      env: {
        E2E_BACKEND_PORT: BACKEND_PORT,
      },
    },
    {
      command: `npx next dev --port ${FRONTEND_PORT}`,
      url: `http://127.0.0.1:${FRONTEND_PORT}`,
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        NEXT_PUBLIC_API_BASE_URL: `http://127.0.0.1:${BACKEND_PORT}`,
      },
    },
  ],
});
