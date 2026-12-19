import { defineHandler } from "void";
import { isIssueId } from "../src/issue";
import { htmlResponse } from "../src/respond";
import { PAGE_SIZE } from "../src/limits";
import { listIssues } from "../src/store";
import { ArchivePage } from "../src/ui";

export const GET = defineHandler(async (c) => {
  const raw = c.req.query("before");
  const before = raw && isIssueId(raw) ? raw : undefined;
  const page = await listIssues(before, PAGE_SIZE);
  return htmlResponse(<ArchivePage items={page.items} next={page.next} before={before} />);
});
