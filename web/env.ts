import { defineEnv, string } from "void/env";

export default defineEnv({
  // POST /api/issues の Bearer token。本番は void secret put NEWS_API_TOKEN で入れる。手元は .env に書く。
  // 未設定でも Worker は動き、POST は全部 401 になる（src/auth.ts）。初回の void deploy は secret より先に Worker を作るため optional にしている
  NEWS_API_TOKEN: string().optional(),
  // /api/state の Bearer token（STATE_API.md）。本番は void secret put STATE_API_TOKEN で入れる。手元は .env に書く。
  // 投稿の本文とメールの宛先が入るので NEWS_API_TOKEN と分ける。未設定なら /api/state は全部 401 になる
  STATE_API_TOKEN: string().optional(),
});
