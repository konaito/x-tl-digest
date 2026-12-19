import { defineConfig } from "void/config";

// 公開先のホスト名は NEWS_DOMAIN で渡す。無いときは workers.dev に出す。
// D1 の ID は初回の void deploy が void.lock.json に書く。
const domain = process.env.NEWS_DOMAIN;

export default defineConfig({
  inference: { appType: "void" },
  worker: {
    compatibility_date: "2026-12-01",
    compatibility_flags: ["nodejs_compat"],
  },
  cloudflare: {
    name: process.env.NEWS_WORKER_NAME ?? "x-tl-digest-news",
    workers_dev: !domain,
    preview_urls: false,
    routes: domain ? [{ pattern: domain, custom_domain: true }] : [],
    observability: { enabled: true },
  },
  routing: {
    alwaysUseHttps: true,
    headers: {
      "/*": ["X-Content-Type-Options: nosniff", "Referrer-Policy: strict-origin-when-cross-origin"],
    },
  },
});
