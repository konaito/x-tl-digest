import { defineConfig } from "vite";
import { voidPlugin } from "void";

export default defineConfig({
  oxc: { jsx: { runtime: "automatic", importSource: "void/jsx" } },
  // Workers AI は手元の模擬が無い。手元の dev が Cloudflare の認証を求めて本物を呼ばないようにする。
  plugins: [voidPlugin({ remoteBindings: false })],
  server: { host: "127.0.0.1", port: 5317 },
});
