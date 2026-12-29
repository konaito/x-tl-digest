import { defineHandler } from "void";
import { parseSendId, patchSend, SendPatchBody } from "../../../../src/state";
import { readStateBody, requireStateDb } from "../../../../src/state-http";

export const PATCH = defineHandler(async (c) => {
  const id = parseSendId(c.req.param("id") ?? "");
  if (id === undefined) return c.json({ ok: false, error: "not_found" }, 404);
  const parsed = await readStateBody(c.req.raw, SendPatchBody);
  if (!parsed.ok) return c.json(parsed.body, parsed.status);
  const result = await patchSend(requireStateDb(c.env), id, parsed.value);
  return c.json(result.body, result.status);
});
