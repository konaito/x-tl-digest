# web/

news.konaito.com の Web 版。Void（Cloudflare Workers、D1）のアプリ。

- PR を出す前に `cloudflare-do-safety` スキルを実行し、結果を PR 本文の「cloudflare-do-safety」欄に書く。本番デプロイは main へのマージで `.github/workflows/void-deploy.yml` が行う。手元の `void deploy` はしない
- D1 のスキーマを変えたら `bunx void db generate` で作ったマイグレーションを同じ PR でコミットする。適用済みのマイグレーションは書き換えない
- 公開の経路は、1回の要求で読む行数を `LIMIT` で固定する（`src/limits.ts`）
- 検証は `.claude/skills/verify-x-tl-digest/` の Web 版のシナリオで行う
