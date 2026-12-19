import { describe, expect, test } from "bun:test";
import { sourceLabel } from "../src/source";

describe("sourceLabel", () => {
  test("ホストから www. を外し、パスの末尾の / とクエリを表示しない", () => {
    expect(sourceLabel("https://www.nikkei.com/article/DGXZQOUC282FC0Y6A121C2000000/?n_cid=SNSTW001&n_tw=1")).toEqual({
      host: "nikkei.com",
      path: "/article/DGXZQOUC282FC0Y6A121C2000000",
    });
  });

  test("ドメインだけの URL はパスが空", () => {
    expect(sourceLabel("https://example.com/")).toEqual({ host: "example.com", path: "" });
  });

  test("パーセントエンコードされたパスを読める字に戻す", () => {
    expect(sourceLabel("https://note.com/a/n/%E6%97%A5%E6%9C%AC")).toEqual({ host: "note.com", path: "/a/n/日本" });
  });

  test("戻せないエンコードと URL でない文字列はそのまま出す", () => {
    expect(sourceLabel("https://example.com/%E0%A4%A").path).toBe("/%E0%A4%A");
    expect(sourceLabel("not a url")).toEqual({ host: "not a url", path: "" });
  });
});
