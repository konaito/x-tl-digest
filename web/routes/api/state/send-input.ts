import { defineHandler } from "void";
import { MAX_LOOKBACK_HOURS, nowIso, parseLookbackHours, readSendInput } from "../../../src/state";
import { invalid, requireStateDb } from "../../../src/state-http";

export const GET = defineHandler(async (c) => {
  const hours = parseLookbackHours(c.req.query("lookback_hours"));
  if (hours === undefined) {
    const failure = invalid([{ path: "lookback_hours", message: `lookback_hours は1〜${MAX_LOOKBACK_HOURS}の整数にする` }]);
    return c.json(failure.body, failure.status);
  }
  const result = await readSendInput(requireStateDb(c.env), hours, nowIso());
  return c.json(result.body, result.status);
});
