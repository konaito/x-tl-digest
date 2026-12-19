import { defineHandler } from "void";
import { isIssueId } from "../../src/issue";
import { textResponse } from "../../src/respond";
import { getIssue } from "../../src/store";

export const GET = defineHandler(async (c) => {
  const id = c.req.param("id") ?? "";
  const issue = isIssueId(id) ? await getIssue(id) : undefined;
  if (!issue) return textResponse(JSON.stringify({ ok: false, error: "not found" }), "application/json", 404);
  return textResponse(`${JSON.stringify(issue, null, 2)}\n`, "application/json");
});
