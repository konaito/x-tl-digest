// ページの cache と fetch のハンドラは置かない。号が1日に数回増える SSR なので、precache すると
// デプロイ直後に古い HTML が残る（別のアプリで起きた事故）。

const FALLBACK = { title: "x-tl-digest", body: "新しい号が載りました", url: "/" };
const ICON = "/pwa-192x192.png";

self.addEventListener("install", () => {
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

function sameOriginUrl(value) {
  if (typeof value !== "string") return FALLBACK.url;
  try {
    const url = new URL(value, self.location.origin);
    return url.origin === self.location.origin ? url.href : FALLBACK.url;
  } catch {
    return FALLBACK.url;
  }
}

function readPayload(data) {
  let payload = {};
  try {
    payload = data ? data.json() : {};
  } catch {
    payload = {};
  }
  if (!payload || typeof payload !== "object") payload = {};
  const title = typeof payload.title === "string" && payload.title ? payload.title : FALLBACK.title;
  const body = typeof payload.body === "string" && payload.body ? payload.body : FALLBACK.body;
  const tag = typeof payload.tag === "string" && payload.tag ? payload.tag : undefined;
  return { title, body, tag, url: sameOriginUrl(payload.url) };
}

// Safari は通知を出さない push を続けると購読を取り消すので、data が読めなくても必ず通知を出す。
self.addEventListener("push", (event) => {
  const { title, body, tag, url } = readPayload(event.data);
  event.waitUntil(self.registration.showNotification(title, { body, icon: ICON, tag, data: { url }, lang: "ja" }));
});

async function focusOrOpen(url) {
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  const same = windows.find((client) => client.url === url);
  if (same) return same.focus();
  return self.clients.openWindow(url);
}

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = sameOriginUrl(event.notification.data && event.notification.data.url);
  event.waitUntil(focusOrOpen(url));
});

function base64UrlToBytes(value) {
  const base64 = (value + "=".repeat((4 - (value.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

// options.applicationServerKey を返さないブラウザでは比べられないので、push.js と同じく同じ鍵とみなす。
function sameKey(subscription, key) {
  const current = subscription.options && subscription.options.applicationServerKey;
  if (!current) return true;
  const bytes = new Uint8Array(current);
  return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
}

async function fetchKey() {
  const res = await fetch("/api/push/key");
  if (!res.ok) return null;
  const json = await res.json();
  return json && json.ok && typeof json.publicKey === "string" ? base64UrlToBytes(json.publicKey) : null;
}

function sendJson(method, body) {
  return fetch("/api/push/subscriptions", {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function resubscribe(oldSubscription, newSubscription) {
  let subscription = newSubscription;
  if (!subscription) {
    const key = await fetchKey();
    if (!key) return;
    subscription = await self.registration.pushManager.getSubscription();
    if (subscription && !sameKey(subscription, key)) {
      await subscription.unsubscribe();
      subscription = null;
    }
    if (!subscription) subscription = await self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  }
  await sendJson("POST", subscription);
  if (oldSubscription && oldSubscription.endpoint !== subscription.endpoint) {
    await sendJson("DELETE", { endpoint: oldSubscription.endpoint });
  }
}

self.addEventListener("pushsubscriptionchange", (event) => {
  event.waitUntil(resubscribe(event.oldSubscription, event.newSubscription));
});
