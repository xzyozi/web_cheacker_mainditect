import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const rootDir = dirname(fileURLToPath(import.meta.url));

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@ops-ui/kit": resolve(rootDir, "packages/ops-ui-kit/src/index.ts"),
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: [resolve(rootDir, "packages/ops-ui-kit/test/setup.ts")],
    include: ["packages/*/test/**/*.test.ts?(x)", "apps/*/test/**/*.test.ts?(x)"],
  },
});
