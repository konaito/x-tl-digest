import { describe, expect, test } from "bun:test";
import { sourceLabel } from "../src/source";

describe("sourceLabel", () => {
  test("ホストから www. を外し、クエリが無ければパスの末尾の / を外す", () => {
    expect(sourceLabel("https://www.example.com/article/abc/")).toEqual({ host: "example.com", path: "/article/abc" });
  });

  test("ドメインだけの URL はパスが空", () => {
    expect(sourceLabel("https://example.com/")).toEqual({ host: "example.com", path: "" });
  });

  test("ページを決めるクエリは残し、同じパスの別のページを見分けられる", () => {
    expect(sourceLabel("https://www.youtube.com/watch?v=aaa").path).toBe("/watch?v=aaa");
    expect(sourceLabel("https://www.youtube.com/watch?v=bbb").path).toBe("/watch?v=bbb");
  });

  test("utm_*、fbclid、gclid だけを外し、ほかのクエリは残す", () => {
    expect(sourceLabel("https://example.com/a/?utm_source=x&utm_medium=social").path).toBe("/a");
    expect(sourceLabel("https://example.com/a/?n_cid=1&utm_source=x&fbclid=f").path).toBe("/a/?n_cid=1");
  });

  test("ハッシュは表示しない", () => {
    expect(sourceLabel("https://example.com/docs#section").path).toBe("/docs");
  });

  test("パーセントエンコードされたパスとクエリを読める字に戻す", () => {
    expect(sourceLabel("https://note.com/a/n/%E6%97%A5%E6%9C%AC")).toEqual({ host: "note.com", path: "/a/n/日本" });
    expect(sourceLabel("https://example.com/search?q=%E6%97%A5%E6%9C%AC").path).toBe("/search?q=日本");
  });

  test("戻せないエンコードと URL でない文字列はそのまま出す", () => {
    expect(sourceLabel("https://example.com/%E0%A4%A").path).toBe("/%E0%A4%A");
    expect(sourceLabel("not a url")).toEqual({ host: "not a url", path: "" });
  });
});
