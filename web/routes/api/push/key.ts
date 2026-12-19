import { defineHandler } from "void";
import { env } from "void/env";
import { pushConfig } from "../../../src/push";

export const GET = defineHandler((c) => {
  const config = pushConfig(env, new URL(c.req.url).origin);
  if (!config) return c.json({ ok: false, error: "通知の鍵がまだ設定されていない" }, 503);
  c.header("Cache-Control", "public, max-age=300");
  return c.json({ ok: true, publicKey: config.publicKey });
});
