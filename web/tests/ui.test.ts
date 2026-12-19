import { describe, expect, test } from "bun:test";
import { IssuePage } from "../src/ui";
import { sampleIssue } from "./sample";

const morning = sampleIssue();
const evening = sampleIssue({ id: "2026-12-19-2001", sent_at: "2026-12-19T11:01:00Z" });

describe("号の目次と日付", () => {
  test("号のページは従来の短いリンクを使い、朝刊と夕刊を日本時間で分ける", async () => {
    for (const [issue, label] of [[morning, "朝刊"], [evening, "夕刊"]] as const) {
      const html = await IssuePage({ issue }).toString();
      expect(html).toContain(label);
      expect(html).toContain('href="#t1"');
      expect(html).toContain('id="t1"');
      expect(html).toContain("&lt;JSON.parse&gt;");
      expect(html).not.toContain("<JSON.parse>");
    }
  });
});
