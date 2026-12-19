#!/usr/bin/env bun
// web-local の受け口。Worker は PUSH_TEST_RECEIVER に入れたこの URL へ、もとの endpoint を x-push-endpoint に付けて送る。
// VAPID の鍵の値と Authorization の生の値は、ログにも標準出力にも書かない（verify_web.py が証拠の漏れを判定する）。
import { appendFileSync } from "node:fs";
import { parseArgs } from "node:util";

const { values } = parseArgs({
  options: { webpush: { type: "string" }, port: { type: "string" }, log: { type: "string" } },
});
if (!values.webpush || !values.port || !values.log) {
  console.error("usage: push_receiver.ts --webpush <写しの tests/webpush.ts> --port <n> --log <deliveries.jsonl>");
  process.exit(2);
}
const log = values.log;
const webpush = await import(values.webpush);
const vapid: { publicKey: string; privateKey: string } = await webpush.newVapidKeys();

type Entry = { subscriber: Awaited<ReturnType<typeof webpush.newSubscriber>>; status: number; delayMs: number };
const subscribers = new Map<string, Entry>();

async function addSubscriber(request: Request): Promise<Response> {
  const { endpoint, status = 201, delay_ms = 0 } = (await request.json()) as { endpoint: string; status?: number; delay_ms?: number };
  const subscriber = await webpush.newSubscriber(endpoint);
  subscribers.set(endpoint, { subscriber, status, delayMs: delay_ms });
  return Response.json({ endpoint, expirationTime: null, keys: subscriber.keys });
}

async function readVapid(authorization: string | null) {
  if (!authorization) return { ok: false, error: "Authorization が無い" };
  try {
    const claims = await webpush.verifyVapid(authorization, vapid.publicKey);
    return { ok: true, aud: claims.aud, sub: claims.sub, exp: claims.exp };
  } catch (error) {
    return { ok: false, error: String(error) };
  }
}

async function receive(request: Request): Promise<Response> {
  const receivedAt = new Date().toISOString();
  const endpoint = request.headers.get("x-push-endpoint");
  const body = new Uint8Array(await request.arrayBuffer());
  const entry = endpoint ? subscribers.get(endpoint) : undefined;
  let payload: unknown = null;
  let error: string | null = null;
  if (entry) {
    try {
      payload = JSON.parse(await webpush.decryptPush(entry.subscriber, body));
    } catch (e) {
      error = String(e);
    }
  } else {
    error = endpoint ? "知らない endpoint" : "x-push-endpoint が無い";
  }
  const status = entry?.status ?? 400;
  if (entry?.delayMs) await Bun.sleep(entry.delayMs);
  appendFileSync(
    log,
    `${JSON.stringify({
      received_at: receivedAt,
      responded_at: new Date().toISOString(),
      endpoint,
      known: Boolean(entry),
      status,
      delay_ms: entry?.delayMs ?? 0,
      bytes: body.length,
      headers: {
        "content-encoding": request.headers.get("content-encoding"),
        "content-type": request.headers.get("content-type"),
        ttl: request.headers.get("ttl"),
        urgency: request.headers.get("urgency"),
      },
      vapid: await readVapid(request.headers.get("authorization")),
      payload,
      error,
    })}\n`,
  );
  return new Response(null, { status });
}

const server = Bun.serve({
  hostname: "127.0.0.1",
  port: Number(values.port),
  async fetch(request) {
    const { pathname } = new URL(request.url);
    if (request.method === "GET" && pathname === "/control/health") return Response.json({ ok: true });
    if (request.method === "GET" && pathname === "/control/vapid") return Response.json(vapid);
    if (request.method === "POST" && pathname === "/control/subscribers") return addSubscriber(request);
    if (request.method === "POST" && pathname === "/push") return receive(request);
    return new Response(null, { status: 404 });
  },
});
console.log(JSON.stringify({ ready: true, port: server.port }));
