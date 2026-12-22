// 自分で立てた人のサイトの閲覧を作者の解析に送らないよう、作者の公開先だけで読み込む
if (location.hostname === "news.konaito.com") {
  const tag = document.createElement("script");
  tag.src = "https://analytics.fybe.jp/analytics.js";
  // 検索した語を送らない。ここに無いパスと、クエリは、直前のページの URL としても送られない
  tag.dataset.include = "/ /archive /keywords /issues/*";
  tag.async = true;
  document.head.append(tag);
}
