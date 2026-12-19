import { defineConfig } from "vite";
import { voidPlugin } from "void";

export default defineConfig({
  oxc: { jsx: { runtime: "automatic", importSource: "void/jsx" } },
  plugins: [voidPlugin()],
  server: { host: "127.0.0.1", port: 5317 },
});
