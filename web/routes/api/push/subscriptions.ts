import { defineHandler } from "void";
import { env } from "void/env";
import { PUSH_BODY_MAX_BYTES } from "../../../src/limits";
import { deleteSubscription, parseEndpoint, parseSubscription, pushConfig, saveSubscription } from "../../../src/push";

type Body = { ok: true; value: unknown } | { ok: false; status: 400 | 413; error: string };

async function readBody(request: Request): Promise<Body> {
  const tooLarge = { ok: false, status: 413, error: `本文は ${PUSH_BODY_MAX_BYTES} バイトまで` } as const;
  if (Number(request.headers.get("content-length") ?? 0) > PUSH_BODY_MAX_BYTES) return tooLarge;
  const raw = await request.text();
  if (new TextEncoder().encode(raw).byteLength > PUSH_BODY_MAX_BYTES) return tooLarge;
  try {
    return { ok: true, value: JSON.parse(raw) };
  } catch {
    return { ok: false, status: 400, error: "本文が JSON ではない" };
  }
}

export const POST = defineHandler(async (c) => {
  if (!pushConfig(env, new URL(c.req.url).origin)) return c.json({ ok: false, error: "通知の鍵がまだ設定されていない" }, 503);
  const body = await readBody(c.req.raw);
  if (!body.ok) return c.json({ ok: false, error: body.error }, body.status);
  const parsed = parseSubscription(body.value);
  if (!parsed.ok) return c.json({ ok: false, error: parsed.problem }, 400);
  const saved = await saveSubscription(parsed.subscription);
  if (saved === "full") return c.json({ ok: false, error: "通知の登録が上限に達している" }, 503);
  return c.json({ ok: true, created: saved === "created" }, saved === "created" ? 201 : 200);
});

export const DELETE = defineHandler(async (c) => {
  const body = await readBody(c.req.raw);
  if (!body.ok) return c.json({ ok: false, error: body.error }, body.status);
  const parsed = parseEndpoint(body.value);
  if (!parsed.ok) return c.json({ ok: false, error: parsed.problem }, 400);
  return c.json({ ok: true, deleted: await deleteSubscription(parsed.endpoint) });
});
