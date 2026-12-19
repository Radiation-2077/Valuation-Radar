import { fileURLToPath, URL } from "node:url";

import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

const demoRoot = fileURLToPath(new URL(".", import.meta.url));
const repoRoot = fileURLToPath(new URL("..", import.meta.url));
const demoSource = fileURLToPath(new URL("./src", import.meta.url));
const webSource = fileURLToPath(new URL("../apps/web/src", import.meta.url));

export default defineConfig({
  base: "./",
  plugins: [vue()],
  resolve: {
    alias: [
      {
        find: /^@\/api\/client$/,
        replacement: fileURLToPath(
          new URL("./src/apiClient.ts", import.meta.url),
        ),
      },
      {
        find: /^@\//,
        replacement: `${webSource}/`,
      },
      {
        find: /^@demo\//,
        replacement: `${demoSource}/`,
      },
    ],
  },
  server: {
    fs: {
      allow: [repoRoot, demoRoot, webSource],
    },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
  },
});
