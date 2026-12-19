import { defineHandler } from "void";
import { htmlResponse } from "../src/respond";
import { KEYWORD_LIST_LIMIT, KEYWORD_TOPICS_LIMIT, keywordPage } from "../src/limits";
import { keywordIndex, keywordTopics } from "../src/store";
import { KeywordPage, KeywordsPage } from "../src/ui";

export const GET = defineHandler(async (c) => {
  const query = (c.req.query("k") ?? "").trim();
  if (!query) {
    const page = keywordPage(c.req.query("page"));
    const { keywords, total } = await keywordIndex(KEYWORD_LIST_LIMIT, (page - 1) * KEYWORD_LIST_LIMIT);
    return htmlResponse(<KeywordsPage keywords={keywords} total={total} page={page} pageSize={KEYWORD_LIST_LIMIT} />);
  }
  const found = await keywordTopics(query, KEYWORD_TOPICS_LIMIT);
  return htmlResponse(<KeywordPage query={query} found={found} />, found ? 200 : 404);
});
