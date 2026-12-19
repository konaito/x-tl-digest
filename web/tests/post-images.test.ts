import { describe, expect, test } from "bun:test";
import { POST_IMAGES_MAX, issueFromBody, parseIssue } from "../src/issue";
import { sampleIssue } from "./sample";

function withImages(images: unknown) {
  const issue = sampleIssue();
  (issue.topics[0].posts[0] as Record<string, unknown>).images = images;
  return issue;
}

function postOf(input: unknown) {
  const result = parseIssue(input);
  if (!result.ok) throw new Error(JSON.stringify(result.problems));
  return result.issue.topics[0].posts[0];
}

describe("posts[].images", () => {
  test("pbs.twimg.com の https の URL を受け取り、順を保って残す", () => {
    const images = ["https://pbs.twimg.com/media/A.jpg", "https://pbs.twimg.com/media/B.png"];
    expect(postOf(withImages(images)).images).toEqual(images);
  });

  test("項目が無い投稿は images を持たない", () => {
    expect("images" in postOf(sampleIssue())).toBe(false);
  });

  test("空の配列は images を持たない形にする", () => {
    expect("images" in postOf(withImages([]))).toBe(false);
  });

  test("ホスト違い、http、文字列でないもの、重複を落とし、号は断らない", () => {
    const post = postOf(
      withImages([
        "https://pbs.twimg.com/media/A.jpg",
        "http://pbs.twimg.com/media/B.jpg",
        "https://pbs.twimg.com.evil.example/media/C.jpg",
        "https://video.twimg.com/D.mp4",
        42,
        null,
        "not a url",
        "https://pbs.twimg.com/media/A.jpg",
      ]),
    );
    expect(post.images).toEqual(["https://pbs.twimg.com/media/A.jpg"]);
  });

  test(`${POST_IMAGES_MAX}枚を超えた分は落とす`, () => {
    const images = Array.from({ length: 6 }, (_, i) => `https://pbs.twimg.com/media/${i}.jpg`);
    expect(postOf(withImages(images)).images).toEqual(images.slice(0, POST_IMAGES_MAX));
  });

  test("配列でない images は落とし、号は断らない", () => {
    expect("images" in postOf(withImages("https://pbs.twimg.com/media/A.jpg"))).toBe(false);
  });

  test("保存した本文から読み戻すと images が残る", () => {
    const result = parseIssue(withImages(["https://pbs.twimg.com/media/A.jpg"]));
    if (!result.ok) throw new Error("parse");
    const back = issueFromBody(JSON.stringify(result.issue));
    expect(back.topics[0].posts[0].images).toEqual(["https://pbs.twimg.com/media/A.jpg"]);
  });
});
