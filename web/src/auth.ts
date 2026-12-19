export const MIN_TOKEN_LENGTH = 32;

async function sha256(text: string): Promise<Uint8Array> {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text)));
}

export async function isAuthorized(header: string | undefined, token: string | undefined): Promise<boolean> {
  if (!token || token.length < MIN_TOKEN_LENGTH || !header) return false;
  const match = /^Bearer\s+(\S+)\s*$/i.exec(header);
  if (!match) return false;
  const [given, expected] = await Promise.all([sha256(match[1]), sha256(token)]);
  let diff = 0;
  for (let i = 0; i < expected.length; i++) diff |= given[i] ^ expected[i];
  return diff === 0;
}
