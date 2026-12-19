import { defineHandler } from "void";
import { isIssueId } from "../../src/issue";
import { htmlResponse } from "../../src/respond";
import { getIssue, neighbors } from "../../src/store";
import { IssuePage, NotFoundPage } from "../../src/ui";

export const GET = defineHandler(async (c) => {
  const id = c.req.param("id") ?? "";
  const issue = isIssueId(id) ? await getIssue(id) : undefined;
  if (!issue) return htmlResponse(<NotFoundPage />, 404);
  const { older, newer } = await neighbors(id);
  return htmlResponse(<IssuePage issue={issue} older={older} newer={newer} />);
});
