import { defineEnv, string } from "void/env";

export default defineEnv({
  // POST /api/issues の Bearer token。本番は void secret put NEWS_API_TOKEN で入れる。手元は .env に書く。
  // 未設定でも Worker は動き、POST は全部 401 になる（src/auth.ts）。初回の void deploy は secret より先に Worker を作るため optional にしている
  NEWS_API_TOKEN: string().optional(),
  // /api/state の Bearer token（STATE_API.md）。本番は void secret put STATE_API_TOKEN で入れる。手元は .env に書く。
  // 投稿の本文とメールの宛先が入るので NEWS_API_TOKEN と分ける。未設定なら /api/state は全部 401 になる
  STATE_API_TOKEN: string().optional(),
  // Web Push の VAPID の鍵（base64url）。公開鍵は 65 バイトの非圧縮の点、秘密鍵は 32 バイトの d。本番は void secret put で入れる（README の Web 版の節）。
  // どちらかが無い間は、通知の口が 503 を返し、新しい号でも通知を送らない
  VAPID_PUBLIC_KEY: string().optional(),
  VAPID_PRIVATE_KEY: string().optional(),
  // 手元の検証だけで使う。loopback の http の URL を入れると、通知を push のサービスでなくこの受け口に送る。ほかの値は無視する
  PUSH_TEST_RECEIVER: string().optional(),
  // 手元の検証だけで使う。loopback の http の URL を入れると、ソースのページの og:image を本物のサイトでなくここへ取りに行く（src/og-image.ts）。ほかの値は無視する
  SOURCE_FETCH_TEST_ORIGIN: string().optional(),
});
