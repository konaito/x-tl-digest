import { defineHandler } from "void";
import { textResponse } from "../src/respond";
import { FEED_SIZE } from "../src/limits";
import { latestIssues } from "../src/store";
import { atomFeed } from "../src/text";

export const GET = defineHandler(async (c) => {
  const issues = await latestIssues(FEED_SIZE);
  const updated = issues[0] ? new Date(issues[0].sent_at).toISOString() : new Date(0).toISOString();
  return textResponse(atomFeed(issues, new URL(c.req.url).origin, updated), "application/atom+xml");
});
