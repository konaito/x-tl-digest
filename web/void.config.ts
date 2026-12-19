import { defineConfig } from "void/config";

// 公開先のホスト名。自分の分を立てるときはここを書き換え、void.lock.json を消してから初回の void deploy をする（README の Web 版の節）。
// 環境変数から読むと、変数を付けずに走らせた void のコマンドが void.lock.json の routes と workers_dev を書き換えるので、ここに書く。
// D1 の ID は初回の void deploy が void.lock.json に書く。
const DOMAIN = "news.konaito.com";

export default defineConfig({
  inference: { appType: "void" },
  worker: {
    compatibility_date: "2026-12-01",
    compatibility_flags: ["nodejs_compat"],
  },
  cloudflare: {
    name: "x-tl-digest-news",
    workers_dev: false,
    preview_urls: false,
    routes: [{ pattern: DOMAIN, custom_domain: true }],
    observability: { enabled: true },
  },
  routing: {
    alwaysUseHttps: true,
    headers: {
      "/*": ["X-Content-Type-Options: nosniff", "Referrer-Policy: strict-origin-when-cross-origin"],
    },
  },
});
