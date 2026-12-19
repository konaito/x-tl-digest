import { defineHandler } from "void";
import { htmlResponse } from "../src/respond";
import { FRONT_DAY_ISSUES, FRONT_KEYWORDS, FRONT_WORD_ISSUES, FRONT_WORD_TOPICS } from "../src/limits";
import { sameDayIssues, wholeIssues } from "../src/front";
import { frontTopics, issueTotal, latestIssues, topKeywords } from "../src/store";
import { archiveRedirect } from "../src/text";
import { FrontPage } from "../src/ui";

export const GET = defineHandler(async (c) => {
  const moved = archiveRedirect(c.req.query("before"));
  if (moved) return new Response(null, { status: 301, headers: { location: moved } });
  const [recent, keywords, topics, total] = await Promise.all([
    latestIssues(FRONT_DAY_ISSUES),
    topKeywords(FRONT_KEYWORDS),
    frontTopics(FRONT_WORD_ISSUES, FRONT_WORD_TOPICS),
    issueTotal(),
  ]);
  return htmlResponse(
    <FrontPage today={sameDayIssues(recent)} keywords={keywords} topics={wholeIssues(topics, FRONT_WORD_TOPICS)} issueTotal={total} />,
  );
});
