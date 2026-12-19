import { defineMiddleware } from "void";
import { env } from "void/env";
import { isAuthorized } from "../../../src/auth";
import { unauthorized } from "../../../src/state-http";

export default defineMiddleware(async (c, next) => {
  if (!(await isAuthorized(c.req.header("authorization"), env.STATE_API_TOKEN))) {
    c.header("Cache-Control", "no-store");
    return c.json(unauthorized.body, unauthorized.status);
  }
  await next();
  c.res.headers.set("Cache-Control", "no-store");
});
