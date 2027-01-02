import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

/** Ports of their own, so the tests can run next to `make up` and a dev server. */
const WEB = 3101;
const API = 8101;
const OLLAMA = 11501;
export const API_LOG = join(tmpdir(), "ai-platform-e2e-api.log");
export const OLLAMA_URL = `http://localhost:${OLLAMA}`;

const stop = { signal: "SIGTERM", timeout: 15_000 } as const;

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  workers: 2,
  reporter: "list",
  use: { baseURL: `http://localhost:${WEB}`, trace: "retain-on-failure" },
  webServer: [
    {
      command: "node e2e/fake-ollama.mjs",
      url: `${OLLAMA_URL}/closed`,
      env: { PORT: `${OLLAMA}` },
    },
    {
      command: "uv run --directory ../api python -m tests.web_stack",
      url: `http://localhost:${API}/health`,
      env: {
        E2E_API_PORT: `${API}`,
        E2E_API_LOG: API_LOG,
        E2E_WEB_URL: `http://localhost:${WEB}`,
        E2E_OLLAMA_URL: OLLAMA_URL,
      },
      gracefulShutdown: stop,
      timeout: 60_000,
    },
    {
      command: `pnpm build && pnpm exec next start --port ${WEB}`,
      url: `http://localhost:${WEB}/login`,
      env: { API_URL: `http://localhost:${API}` },
      timeout: 120_000,
    },
  ],
});
