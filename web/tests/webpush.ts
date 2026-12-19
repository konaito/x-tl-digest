const encoder = new TextEncoder();

type Bytes = Uint8Array<ArrayBuffer>;

export function toBase64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function fromBase64Url(text: string): Bytes {
  const padded = text.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(text.length / 4) * 4, "=");
  return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
}

function concat(...parts: Uint8Array[]): Bytes {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let offset = 0;
  for (const part of parts) {
    out.set(part, offset);
    offset += part.length;
  }
  return out;
}

export type Subscriber = {
  endpoint: string;
  keys: { p256dh: string; auth: string };
  privateKey: CryptoKey;
  publicRaw: Bytes;
  authSecret: Bytes;
};

export async function newSubscriber(endpoint: string): Promise<Subscriber> {
  const pair = (await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"])) as CryptoKeyPair;
  const publicRaw = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  const authSecret = crypto.getRandomValues(new Uint8Array(16));
  return {
    endpoint,
    keys: { p256dh: toBase64Url(publicRaw), auth: toBase64Url(authSecret) },
    privateKey: pair.privateKey,
    publicRaw,
    authSecret,
  };
}

export async function newVapidKeys(): Promise<{ publicKey: string; privateKey: string }> {
  const pair = (await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"])) as CryptoKeyPair;
  const publicRaw = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  const jwk = await crypto.subtle.exportKey("jwk", pair.privateKey);
  return { publicKey: toBase64Url(publicRaw), privateKey: jwk.d as string };
}

async function hkdf(salt: Bytes, ikm: Bytes, info: Bytes, length: number): Promise<Bytes> {
  const key = await crypto.subtle.importKey("raw", ikm, "HKDF", false, ["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt, info }, key, length * 8));
}

// RFC 8291 §3.4 と RFC 8188 §2 の受け手の側。1つのレコードだけを扱う
export async function decryptPush(subscriber: Subscriber, body: Bytes): Promise<string> {
  const salt = body.slice(0, 16);
  const idLength = body[20];
  const senderPublic = body.slice(21, 21 + idLength);
  const ciphertext = body.slice(21 + idLength);
  const senderKey = await crypto.subtle.importKey("raw", senderPublic, { name: "ECDH", namedCurve: "P-256" }, false, []);
  const shared = new Uint8Array(await crypto.subtle.deriveBits({ name: "ECDH", public: senderKey }, subscriber.privateKey, 256));
  const keyInfo = concat(encoder.encode("WebPush: info\0"), subscriber.publicRaw, senderPublic);
  const ikm = await hkdf(subscriber.authSecret, shared, keyInfo, 32);
  const cek = await hkdf(salt, ikm, encoder.encode("Content-Encoding: aes128gcm\0"), 16);
  const nonce = await hkdf(salt, ikm, encoder.encode("Content-Encoding: nonce\0"), 12);
  const aes = await crypto.subtle.importKey("raw", cek, "AES-GCM", false, ["decrypt"]);
  const padded = new Uint8Array(await crypto.subtle.decrypt({ name: "AES-GCM", iv: nonce }, aes, ciphertext));
  let end = padded.length - 1;
  while (end >= 0 && padded[end] === 0) end--;
  if (padded[end] !== 2) throw new Error(`最後のレコードの区切りが 0x02 でない: ${padded[end]}`);
  return new TextDecoder().decode(padded.slice(0, end));
}

export type VapidClaims = { aud: string; sub: string; exp: number };

// RFC 8292 §3 の vapid スキーム。署名は ES256（r||s）
export async function verifyVapid(authorization: string, vapidPublicKey: string): Promise<VapidClaims> {
  const match = /^vapid t=([^,\s]+),\s*k=([^,\s]+)$/.exec(authorization);
  if (!match) throw new Error(`Authorization が vapid の形でない: ${authorization.slice(0, 20)}`);
  const [, token, k] = match;
  if (k !== vapidPublicKey) throw new Error("k が VAPID の公開鍵と違う");
  const [header, claims, signature] = token.split(".");
  const key = await crypto.subtle.importKey("raw", fromBase64Url(k), { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]);
  const ok = await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, key, fromBase64Url(signature), encoder.encode(`${header}.${claims}`));
  if (!ok) throw new Error("JWT の署名が合わない");
  const head = JSON.parse(new TextDecoder().decode(fromBase64Url(header)));
  if (head.alg !== "ES256") throw new Error(`alg が ES256 でない: ${head.alg}`);
  return JSON.parse(new TextDecoder().decode(fromBase64Url(claims))) as VapidClaims;
}
