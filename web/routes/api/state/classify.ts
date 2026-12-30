import { defineHandler } from "void";
import { type ClassifyAi, handleClassify } from "../../../src/classify";

export const POST = defineHandler(async (c) => {
  const result = await handleClassify(c.req.raw, (c.env as { AI?: ClassifyAi }).AI);
  return c.json(result.body, result.status);
});
