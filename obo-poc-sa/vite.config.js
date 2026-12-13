import { defineConfig } from "vite";
import { fileURLToPath } from "node:url";

export default defineConfig({
  root: fileURLToPath(new URL("./web", import.meta.url)),
  build: {
    outDir: "dist",
    rolldownOptions: {
      input: {
        main: fileURLToPath(new URL("./web/index.html", import.meta.url)),
        redirect: fileURLToPath(new URL("./web/redirect.html", import.meta.url)),
      },
    },
  },
});
