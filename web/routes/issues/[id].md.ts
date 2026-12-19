import { defineHandler } from "void";
import { isIssueId } from "../../src/issue";
import { textResponse } from "../../src/respond";
import { getIssue } from "../../src/store";
import { issueMarkdown } from "../../src/text";

export const GET = defineHandler(async (c) => {
  const id = c.req.param("id") ?? "";
  const issue = isIssueId(id) ? await getIssue(id) : undefined;
  if (!issue) return textResponse("not found\n", "text/plain", 404);
  return textResponse(issueMarkdown(issue, new URL(c.req.url).origin), "text/markdown");
});
