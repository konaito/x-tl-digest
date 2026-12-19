import type { BackfillReport } from "../src/og-image";

const MAX_CALLS = 50;
const MAX_FAILURES = 3;
const WAIT_MS = 1000;
const CALL_TIMEOUT_MS = 120_000;
const STOP_STATUSES = new Set([400, 401, 403, 404, 405, 429]);

type Reply = BackfillReport & { ok: true };

function usage(message: string): never {
  console.error(`${message}\n使い方: NEWS_API_TOKEN=<token> bun scripts/backfill-source-images.ts <ベース URL>`);
  process.exit(2);
}

function isReport(value: unknown): value is Reply {
  const body = value as Partial<Reply> | null;
  return (
    body?.ok === true &&
    [body.processed, body.ok_count, body.none_count, body.error_count, body.remaining].every((n) => Number.isInteger(n) && (n as number) >= 0) &&
    typeof body.error_reasons === "object" &&
    body.error_reasons !== null
  );
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function main(): Promise<number> {
  const base = process.argv[2];
  const token = process.env.NEWS_API_TOKEN;
  if (!base) usage("ベース URL が無い");
  if (!token) usage("環境変数 NEWS_API_TOKEN が無い");
  let endpoint: URL;
  try {
    endpoint = new URL("/api/source-images/backfill", base);
  } catch {
    usage(`ベース URL として読めない: ${base}`);
  }
  if (endpoint.protocol !== "https:" && endpoint.protocol !== "http:") usage("ベース URL は http か https にする");

  const total = { processed: 0, ok_count: 0, none_count: 0, error_count: 0, error_reasons: {} as Record<string, number> };
  let failures = 0;
  for (let call = 1; call <= MAX_CALLS; call++) {
    if (call > 1) await sleep(WAIT_MS * 2 ** failures);
    let response: Response;
    try {
      response = await fetch(endpoint, {
        method: "POST",
        headers: { authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(CALL_TIMEOUT_MS),
      });
    } catch (error) {
      failures++;
      console.error(`${call}回目: 通信の失敗（${failures}回続いた）: ${String(error)}`);
      if (failures >= MAX_FAILURES) return 1;
      continue;
    }
    if (STOP_STATUSES.has(response.status)) {
      console.error(`${call}回目: HTTP ${response.status} で止める。この応答は再試行しない`);
      return 1;
    }
    const body: unknown = await response.json().catch(() => undefined);
    if (!response.ok || !isReport(body)) {
      failures++;
      console.error(`${call}回目: HTTP ${response.status}、応答の形が違う（${failures}回続いた）`);
      if (failures >= MAX_FAILURES) return 1;
      continue;
    }
    failures = 0;
    total.processed += body.processed;
    total.ok_count += body.ok_count;
    total.none_count += body.none_count;
    total.error_count += body.error_count;
    for (const [reason, count] of Object.entries(body.error_reasons)) total.error_reasons[reason] = (total.error_reasons[reason] ?? 0) + count;
    console.log(
      `${call}回目: processed=${body.processed} ok=${body.ok_count} none=${body.none_count} error=${body.error_count} ${JSON.stringify(body.error_reasons)} remaining=${body.remaining}`,
    );
    if (body.remaining === 0) {
      console.log(`終わり: ${JSON.stringify(total)}`);
      return 0;
    }
    if (body.processed === 0) {
      console.error("remaining が残っているのに1件も処理しなかったので止める");
      return 1;
    }
  }
  console.error(`呼び出しの上限 ${MAX_CALLS} 回に達した: ${JSON.stringify(total)}`);
  return 1;
}

process.exit(await main());
