import { defineHandler } from "void";
import { deletePending, nowIso, parsePendingParams, PendingBody, putPending } from "../../../../../src/state";
import { invalid, readStateBody, requireStateDb } from "../../../../../src/state-http";

export const PUT = defineHandler(async (c) => {
  const params = parsePendingParams(c.req.param("kind") ?? "", c.req.param("key") ?? "");
  if (!params.ok) return c.json(invalid(params.problems).body, 400);
  const parsed = await readStateBody(c.req.raw, PendingBody);
  if (!parsed.ok) return c.json(parsed.body, parsed.status);
  const result = await putPending(requireStateDb(c.env), params.kind, params.key, parsed.value, nowIso());
  return c.json(result.body, result.status);
});

export const DELETE = defineHandler(async (c) => {
  const params = parsePendingParams(c.req.param("kind") ?? "", c.req.param("key") ?? "");
  if (!params.ok) return c.json(invalid(params.problems).body, 400);
  const result = await deletePending(requireStateDb(c.env), params.kind, params.key);
  return c.json(result.body, result.status);
});
