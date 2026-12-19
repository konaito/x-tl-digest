import { defineHandler } from "void";
import { textResponse } from "../src/respond";
import { FEED_SIZE } from "../src/limits";
import { listIssues } from "../src/store";
import { llmsTxt } from "../src/text";

export const GET = defineHandler(async (c) => {
  const { items } = await listIssues(undefined, FEED_SIZE);
  return textResponse(llmsTxt(items, new URL(c.req.url).origin), "text/plain");
});
