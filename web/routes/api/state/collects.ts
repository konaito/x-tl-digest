import { defineHandler } from "void";
import { CollectsBody, nowIso, receiveCollects } from "../../../src/state";
import { readStateBody, requireStateDb } from "../../../src/state-http";

export const POST = defineHandler(async (c) => {
  const parsed = await readStateBody(c.req.raw, CollectsBody);
  if (!parsed.ok) return c.json(parsed.body, parsed.status);
  const result = await receiveCollects(requireStateDb(c.env), parsed.value, nowIso());
  return c.json(result.body, result.status);
});
