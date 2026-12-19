import { defineHandler } from "void";
import { apiKeywordLimit } from "../../src/limits";
import { topKeywords } from "../../src/store";

export const GET = defineHandler(async (c) => {
  const keywords = await topKeywords(apiKeywordLimit(c.req.query("limit")));
  c.header("Cache-Control", "public, max-age=60");
  return c.json({ ok: true, keywords });
});
