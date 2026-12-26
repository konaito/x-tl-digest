# web/

news.konaito.com の Web 版。Void（Cloudflare Workers、D1）のアプリ。

- PR を出す前に `cloudflare-do-safety` スキルを実行し、結果を PR 本文の「cloudflare-do-safety」欄に書く
- 本番デプロイは main への push で Cloudflare Workers Builds が行う。ビルドが始まるのは `web/` を変えた push だけである。設定は README.ja.md の「Web 版」にある
- 手元の `void deploy` はしない。`.github/workflows/void-deploy.yml` などのデプロイ用 workflow は足し直さない。足すと Workers Builds と二重にデプロイされる
- D1 のスキーマを変えたら `bunx void db generate` で作ったマイグレーションを同じ PR でコミットする。適用済みのマイグレーションは書き換えない
- 公開の経路は、1回の要求で読む行数を `LIMIT` で固定する（`src/limits.ts`）
- 状態の受け口（`/api/state`）の口、本文、応答、状態コードの正本は `STATE_API.md` である。中身は `src/state.ts` に書き、`routes/api/state/` は認証、本文の検査、呼び出しだけにする
- 検証は `.claude/skills/verify-x-tl-digest/` の Web 版のシナリオで行う
