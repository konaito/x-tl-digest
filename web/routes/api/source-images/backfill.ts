import { defineHandler } from "void";
import { env } from "void/env";
import { isAuthorized } from "../../../src/auth";
import { backfillSourceImages, sourceFetcher } from "../../../src/og-image";

export const POST = defineHandler(async (c) => {
  if (!(await isAuthorized(c.req.header("authorization"), env.NEWS_API_TOKEN))) {
    return c.json({ ok: false, error: "unauthorized" }, 401);
  }
  const report = await backfillSourceImages(sourceFetcher(env.SOURCE_FETCH_TEST_ORIGIN));
  return c.json({ ok: true, ...report });
});
