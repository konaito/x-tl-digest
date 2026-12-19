const [cdpUrl, pageUrl] = process.argv.slice(2);
if (!cdpUrl || !pageUrl) {
  console.error("usage: bun installability.ts <cdp-ws-url> <page-url>");
  process.exit(2);
}

type Reply = { id: number; result?: Record<string, unknown>; error?: { message: string } };

const ws = new WebSocket(cdpUrl);
const pending = new Map<number, (reply: Reply) => void>();
let nextId = 1;

ws.addEventListener("message", (event) => {
  const reply = JSON.parse(String(event.data)) as Reply;
  pending.get(reply.id)?.(reply);
  pending.delete(reply.id);
});

function send(method: string, params: Record<string, unknown> = {}, sessionId?: string): Promise<Reply> {
  const id = nextId++;
  ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
  return new Promise((resolve) => pending.set(id, resolve));
}

await new Promise((resolve, reject) => {
  ws.addEventListener("open", resolve, { once: true });
  ws.addEventListener("error", reject, { once: true });
});
setTimeout(() => {
  console.log(JSON.stringify({ error: "timeout" }));
  process.exit(1);
}, 20_000);

const { result } = await send("Target.getTargets");
const pages = ((result?.targetInfos ?? []) as { targetId: string; type: string; url: string }[]).filter((t) => t.type === "page");
const target = pages.find((t) => t.url === pageUrl) ?? pages.find((t) => t.url.startsWith(pageUrl));
if (!target) {
  console.log(JSON.stringify({ error: "page not found", pages: pages.map((t) => t.url) }));
  process.exit(1);
}
const attached = await send("Target.attachToTarget", { targetId: target.targetId, flatten: true });
const sessionId = attached.result?.sessionId as string;
const [errors, manifest, browser] = await Promise.all([
  send("Page.getInstallabilityErrors", {}, sessionId),
  send("Page.getAppManifest", {}, sessionId),
  send("Browser.getVersion"),
]);
const manifestResult = manifest.result ?? {};
console.log(
  JSON.stringify({
    url: target.url,
    browser: browser.result?.product,
    installabilityErrors: errors.result?.installabilityErrors ?? null,
    installabilityError: errors.error?.message ?? null,
    manifestUrl: manifestResult.url ?? null,
    manifestErrors: manifestResult.errors ?? null,
    manifestParsed: manifestResult.parsed ?? null,
    manifestError: manifest.error?.message ?? null,
  }),
);
process.exit(0);
