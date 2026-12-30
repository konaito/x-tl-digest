import { defineConfig } from "void/config";

// 公開先のホスト名。自分の分を立てるときはここを書き換え、void.lock.json を消してから初回の void deploy をする（README の Web 版の節）。
// 環境変数から読むと、変数を付けずに走らせた void のコマンドが void.lock.json の routes と workers_dev を書き換えるので、ここに書く。
// D1 は2つある。DB は公開する号、STATE_DB は状態の受け口（STATE_API.md）。
// cloudflare.d1_databases を書くと、void.lock.json の記録は配列ごと置き換わる。DB を落とすと号の D1 が別の物になるので、ID まで併記する。
// void deploy が作るのもマイグレーションを当てるのも DB だけである。
// 自分の分を立てるときは、2つの database_id を自分の物に替える。
const DOMAIN = "news.konaito.com";

export default defineConfig({
  // POST /api/state/classify が Workers AI の binding AI で Clef を呼ぶ（STATE_API.md の C7）。
  inference: { appType: "void", bindings: { ai: true } },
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
    d1_databases: [
      {
        binding: "DB",
        database_name: "x-tl-digest-news-db",
        database_id: "973b2c64-14b3-410a-865e-5c33e34b740e",
        migrations_dir: "./db/migrations",
      },
      {
        binding: "STATE_DB",
        database_name: "x-tl-digest-state-db",
        database_id: "64812ea7-b9d3-4444-9178-585fa3fd53c5",
        preview_database_id: "00000000-0000-4000-8000-000000000016",
        migrations_dir: "./state-db/migrations",
      },
    ],
  },
  routing: {
    alwaysUseHttps: true,
    headers: {
      "/*": ["X-Content-Type-Options: nosniff", "Referrer-Policy: strict-origin-when-cross-origin"],
    },
  },
});
