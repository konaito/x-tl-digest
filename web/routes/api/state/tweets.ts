import { defineHandler } from "void";
import { ClassifiedBody, writeClassified } from "../../../src/state";
import { readStateBody } from "../../../src/state-http";

export const PATCH = defineHandler(async (c) => {
  const parsed = await readStateBody(c.req.raw, ClassifiedBody);
  if (!parsed.ok) return c.json(parsed.body, parsed.status);
  const result = await writeClassified(parsed.value);
  return c.json(result.body, result.status);
});
