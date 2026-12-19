import { defineHandler } from "void";
import { htmlResponse } from "../src/respond";
import { FRONT_ISSUES, FRONT_KEYWORDS } from "../src/limits";
import { latestIssues, topKeywords } from "../src/store";
import { archiveRedirect } from "../src/text";
import { FrontPage } from "../src/ui";

export const GET = defineHandler(async (c) => {
  const moved = archiveRedirect(c.req.query("before"));
  if (moved) return new Response(null, { status: 301, headers: { location: moved } });
  const [issues, keywords] = await Promise.all([latestIssues(FRONT_ISSUES), topKeywords(FRONT_KEYWORDS)]);
  return htmlResponse(<FrontPage issues={issues} keywords={keywords} />);
});
