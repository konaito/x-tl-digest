import { describe, expect, test } from "bun:test";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { ArchivePage, FrontPage, IssuePage, KeywordPage, KeywordsPage, NotFoundPage, SearchPage } from "../src/ui";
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

describe("アプリとして入れるボタン", () => {
  test("トップの通知の欄に、初めは隠れた入れるボタンと install.js がある", async () => {
    const html = await FrontPage({ today: [], keywords: [], topics: [] }).toString();
    const push = html.slice(html.indexOf('data-role="push"'), html.indexOf("</section>", html.indexOf('data-role="push"')));
    expect(push).toMatch(/<p class="install-row" data-role="install" data-install-state="loading" hidden(="")?>/);
    expect(push).toContain('<button class="install-button" type="button" data-role="install-button">');
    expect(push).toContain('<script type="module" src="/install.js"></script>');
    expect(existsSync(join(import.meta.dir, "..", "public", "install.js"))).toBe(true);
  });
});

describe("アクセス解析", () => {
  test("検索の結果と 404 のほかのページが visits.js を1回だけ読む", async () => {
    const pages = [
      FrontPage({ today: [], keywords: [], topics: [] }),
      IssuePage({ issue: morning }),
      ArchivePage({ items: [] }),
      KeywordsPage({ keywords: [], total: 0, page: 1, pageSize: 10 }),
      KeywordPage({ query: "語", found: undefined, page: 1, pageSize: 10 }),
    ];
    for (const page of pages) expect((await page.toString()).split('src="/visits.js"').length).toBe(2);
    for (const page of [SearchPage({ query: "語", hits: [] }), NotFoundPage()]) expect(await page.toString()).not.toContain("visits.js");
  });

  test("作者の公開先でだけ、検索のパスを除いたタグを足す", async () => {
    const source = await Bun.file(join(import.meta.dir, "..", "public", "visits.js")).text();
    const load = (hostname: string) => {
      const added: { src: string; dataset: { include?: string } }[] = [];
      const document = { createElement: () => ({ src: "", dataset: {} }), head: { append: (tag: (typeof added)[number]) => added.push(tag) } };
      new Function("location", "document", source)({ hostname }, document);
      return added;
    };
    const [tag] = load("news.konaito.com");
    expect(tag.src).toBe("https://analytics.fybe.jp/analytics.js");
    expect(tag.dataset.include?.split(" ")).toEqual(["/", "/archive", "/keywords", "/issues/*"]);
    for (const host of ["127.0.0.1", "news.example.com"]) expect(load(host)).toEqual([]);
  });
});
