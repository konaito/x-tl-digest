import type { z } from "zod";
import { type Problem, parseState } from "./state";

export const MAX_STATE_BODY_BYTES = 1_000_000;

export type StateFailure = { status: 400 | 401 | 413; body: { ok: false; error: string; problems?: Problem[] } };

export function invalid(problems: Problem[]): StateFailure {
  return { status: 400, body: { ok: false, error: "invalid", problems } };
}

export const unauthorized: StateFailure = { status: 401, body: { ok: false, error: "unauthorized" } };

const tooLarge: StateFailure = { status: 413, body: { ok: false, error: "too_large" } };

export async function readStateBody<S extends z.ZodType>(
  request: Request,
  schema: S,
): Promise<{ ok: true; value: z.infer<S> } | ({ ok: false } & StateFailure)> {
  if (Number(request.headers.get("content-length") ?? 0) > MAX_STATE_BODY_BYTES) return { ok: false, ...tooLarge };
  const raw = await request.text();
  if (new TextEncoder().encode(raw).byteLength > MAX_STATE_BODY_BYTES) return { ok: false, ...tooLarge };
  let input: unknown;
  try {
    input = JSON.parse(raw);
  } catch {
    return { ok: false, status: 400, body: { ok: false, error: "invalid_json" } };
  }
  const parsed = parseState(schema, input);
  return parsed.ok ? parsed : { ok: false, ...invalid(parsed.problems) };
}

export function requireStateDb(env: { STATE_DB?: D1Database }): D1Database {
  if (!env.STATE_DB) throw new Error("状態の受け口の D1（binding STATE_DB）が無い");
  return env.STATE_DB;
}
