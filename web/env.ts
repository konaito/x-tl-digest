import { defineEnv, string } from "void/env";

// POST /api/issues の Bearer token。本番は void secret put NEWS_API_TOKEN で入れる。手元は .env に書く。
// 未設定でも Worker は動き、POST は全部 401 になる（src/auth.ts）。初回の void deploy は secret より先に Worker を作るため optional にしている
export default defineEnv({
  NEWS_API_TOKEN: string().optional(),
});
