import { defineHandler } from "void";
import { nowIso, SendsBody, startSend } from "../../../src/state";
import { readStateBody } from "../../../src/state-http";

export const POST = defineHandler(async (c) => {
  const parsed = await readStateBody(c.req.raw, SendsBody);
  if (!parsed.ok) return c.json(parsed.body, parsed.status);
  const result = await startSend(parsed.value, nowIso());
  return c.json(result.body, result.status);
});
