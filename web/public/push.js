const NOTES = {
  off: "新しい号が載ったときに、この端末へ通知を送ります。",
  on: "この端末で新しい号の通知を受け取っています。",
  busy: "設定しています。",
  error: "設定できませんでした。時間をおいてもう一度お試しください。",
  denied: "このサイトの通知が、ブラウザの設定で拒否されています。設定で許可すると受け取れます。",
  unavailable: "いまは通知の受け付けを止めています。",
  unsupported: "このブラウザは通知に対応していません。",
  "ios-install": "iPhone と iPad では、Safari の共有ボタンから「ホーム画面に追加」し、ホーム画面のアイコンから開いたときだけ通知を受け取れます（iOS 16.4 以降）。",
};

const ACTIONS = { off: "通知を受け取る", on: "通知を止める", error: "もう一度試す" };

const section = document.querySelector('section[data-role="push"]');
const button = section?.querySelector('button[data-role="push-toggle"]');
const note = section?.querySelector('p[data-role="push-note"]');

let key = null;

function render(state) {
  section.dataset.pushState = state;
  note.textContent = NOTES[state];
  if (state === "busy") {
    button.disabled = true;
    return;
  }
  const action = ACTIONS[state];
  button.hidden = !action;
  button.disabled = !action;
  if (action) button.textContent = action;
}

function isIos() {
  return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

function isStandalone() {
  return navigator.standalone === true || window.matchMedia("(display-mode: standalone)").matches;
}

function isSupported() {
  return "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

function base64UrlToBytes(value) {
  const base64 = (value + "=".repeat((4 - (value.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

// options.applicationServerKey を返さないブラウザでは比べられないので、同じ鍵とみなして購読を残す。
function sameKey(subscription) {
  const current = subscription.options?.applicationServerKey;
  if (!current) return true;
  const bytes = new Uint8Array(current);
  return bytes.length === key.length && bytes.every((b, i) => b === key[i]);
}

function sendJson(method, body) {
  return fetch("/api/push/subscriptions", {
    method,
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

async function dropSubscription(subscription) {
  const { endpoint } = subscription;
  await subscription.unsubscribe();
  await sendJson("DELETE", { endpoint }).catch(() => {});
}

async function start() {
  if (isIos() && !isStandalone()) return render("ios-install");
  if (!isSupported()) return render("unsupported");
  if (Notification.permission === "denied") return render("denied");
  try {
    const [res, registration] = await Promise.all([fetch("/api/push/key"), navigator.serviceWorker.register("/sw.js", { scope: "/" })]);
    if (res.status === 503) return render("unavailable");
    if (!res.ok) return render("error");
    const json = await res.json();
    if (!json?.ok || typeof json.publicKey !== "string") return render("error");
    key = base64UrlToBytes(json.publicKey);
    const subscription = await registration.pushManager.getSubscription();
    if (!subscription) return render("off");
    if (sameKey(subscription)) {
      sendJson("POST", subscription).catch(() => {});
      return render("on");
    }
    await dropSubscription(subscription);
    render("off");
  } catch {
    render("error");
  }
}

// Safari は利用者の操作への応答の中でしか通知の許可を求められないので、await より前に requestPermission を呼ぶ。
async function subscribe() {
  const permission = Notification.requestPermission();
  render("busy");
  let subscription = null;
  try {
    const result = await permission;
    if (result === "denied") return render("denied");
    if (result !== "granted") return render("off");
    const registration = await navigator.serviceWorker.ready;
    subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    const res = await sendJson("POST", subscription);
    if (res.ok) return render("on");
    await subscription.unsubscribe();
    render(res.status === 503 ? "unavailable" : "error");
  } catch {
    if (subscription) await subscription.unsubscribe().catch(() => {});
    render(Notification.permission === "denied" ? "denied" : "error");
  }
}

async function unsubscribe() {
  render("busy");
  try {
    const registration = await navigator.serviceWorker.ready;
    const subscription = await registration.pushManager.getSubscription();
    if (subscription) await dropSubscription(subscription);
    render("off");
  } catch {
    render("error");
  }
}

if (section && button && note) {
  button.addEventListener("click", () => {
    const state = section.dataset.pushState;
    if (state === "off") subscribe();
    else if (state === "on") unsubscribe();
    else if (state === "error") {
      render("busy");
      start();
    }
  });
  start();
}
