import { defineHandler } from "void";
import { htmlResponse } from "../src/respond";
import { SEARCH_MAX_LENGTH, SEARCH_MIN_LENGTH } from "../src/limits";
import { searchIssues } from "../src/store";
import { matchTopics } from "../src/search";
import { SearchPage } from "../src/ui";

export const GET = defineHandler(async (c) => {
  const query = (c.req.query("q") ?? "").trim();
  if (query.length < SEARCH_MIN_LENGTH || query.length > SEARCH_MAX_LENGTH) {
    const problem = `${SEARCH_MIN_LENGTH}〜${SEARCH_MAX_LENGTH}文字で入れてください。`;
    return htmlResponse(<SearchPage query={query} hits={[]} problem={problem} />, query ? 400 : 200);
  }
  const hits = (await searchIssues(query)).map((issue) => ({ issue, topics: matchTopics(issue, query) }));
  return htmlResponse(<SearchPage query={query} hits={hits.filter((hit) => hit.topics.length > 0)} />);
});
