"""投稿の画像（#38）。取得した投稿の media から URL を取り出して tweets に残し、Web 版の号の posts に images として入れる。

画像の URL は https で pbs.twimg.com のものを4枚まで持つ。メールと Discord には出さない。
"""

import json
import sqlite3
from datetime import datetime, timezone

from twikit.tweet import tweet_from_data

import digest
from test_golden_ja import check_golden, claude, collect_then_send  # noqa: F401
from test_keywords import WEB_LINK_HTML, WEB_LINK_TEXT
from test_web import web  # noqa: F401

PHOTOS = [f"https://pbs.twimg.com/media/P{i}.jpg" for i in range(5)]
VIDEO_THUMB = "https://pbs.twimg.com/ext_tw_video_thumb/9/pu/img/V.jpg"
GIF_THUMB = "https://pbs.twimg.com/tweet_video_thumb/G.jpg"
OLD_TWEETS_SCHEMA = digest.SCHEMA.replace("  images TEXT,\n", "")


def media(url: str, kind: str = "photo") -> dict:
    return {"type": kind, "id_str": url.rsplit("/", 1)[-1], "media_url_https": url, "original_info": {}}


def payload(tid: str, entries: list[dict], *, only_entities: bool = False, **legacy) -> dict:
    tweet_legacy = {
        "full_text": f"post {tid}", "lang": "ja", "created_at": "Sat Dec 19 01:00:00 +0000 2026",
        "favorite_count": 1, "retweet_count": 0, "entities": {"urls": []}, **legacy,
    }
    if only_entities:
        tweet_legacy["entities"]["media"] = entries
    elif entries:
        tweet_legacy["extended_entities"] = {"media": entries}
        tweet_legacy["entities"]["media"] = entries[:1]
    return {"result": {
        "__typename": "Tweet", "rest_id": tid, "views": {"count": "10", "state": "EnabledWithCount"},
        "core": {"user_results": {"result": {"rest_id": f"u{tid}", "core": {"screen_name": f"user{tid}",
                                                                           "name": f"User {tid}"}}}},
        "legacy": tweet_legacy,
    }}


def row_of(data: dict) -> dict:
    return digest.to_row(tweet_from_data(None, data), "2026-12-19T01:00:00+00:00")


def images_of(data: dict) -> list[str]:
    return json.loads(row_of(data)["images"])


# --- 取得した投稿から取り出す ---


def test_photos_are_kept_up_to_four_from_extended_entities():
    assert images_of(payload("1", [media(u) for u in PHOTOS])) == PHOTOS[:4]


def test_video_and_gif_keep_their_thumbnails():
    entries = [media(VIDEO_THUMB, "video"), media(GIF_THUMB, "animated_gif")]
    assert images_of(payload("1", entries)) == [VIDEO_THUMB, GIF_THUMB]


def test_media_only_in_entities_is_read():
    assert images_of(payload("1", [media(PHOTOS[0])], only_entities=True)) == PHOTOS[:1]


def test_post_without_media_has_no_images():
    assert images_of(payload("1", [])) == []


def test_only_https_urls_on_pbs_twimg_com_are_kept():
    entries = [media("http://pbs.twimg.com/media/A.jpg"), media("https://video.twimg.com/x.mp4"),
               media("https://pbs.twimg.com.evil.example/media/B.jpg"), media(PHOTOS[0]), media(PHOTOS[0])]
    assert images_of(payload("1", entries)) == PHOTOS[:1]


def test_broken_media_keeps_the_post_without_images():
    broken = {"id_str": "x", "media_url_https": PHOTOS[0]}
    row = row_of(payload("1", [broken]))
    assert row["text"] == "post 1" and json.loads(row["images"]) == []


def test_retweet_keeps_the_images_of_the_original_post():
    original = payload("2", [media(PHOTOS[1])])
    retweet = payload("1", [], retweeted_status_result=original)
    row = row_of(retweet)
    assert row["id"] == "2" and json.loads(row["images"]) == PHOTOS[1:2]


def test_images_of_the_quoted_post_are_not_taken():
    quoted = payload("2", [media(PHOTOS[1])])
    post = payload("1", [])
    post["result"]["quoted_status_result"] = quoted
    assert images_of(post) == []


# --- DB ---


def test_existing_db_without_the_column_gets_it(env):
    digest.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    old = sqlite3.connect(digest.DB_PATH)
    old.executescript(OLD_TWEETS_SCHEMA)
    old.execute("INSERT INTO tweets (id, author, text, urls) VALUES ('1', 'user1', 'post 1', '[]')")
    old.commit()
    old.close()

    db = digest.open_db()
    try:
        assert "images" in {r[1] for r in db.execute("PRAGMA table_info(tweets)")}
        assert db.execute("SELECT images FROM tweets WHERE id = '1'").fetchone()["images"] is None
    finally:
        db.close()
    digest.open_db().close()


def test_fetched_images_are_stored(env):
    env.images = {"1": PHOTOS[:2]}
    env.fetches = [[1, 2]]
    assert env.run("--collect") == 0
    rows = {r["id"]: r["images"] for r in env.sql("SELECT id, images FROM tweets")}
    assert {k: json.loads(v) for k, v in rows.items()} == {"1": PHOTOS[:2], "2": []}


# --- Web 版の号 ---


def test_issue_posts_carry_images_and_mail_and_discord_do_not(env, claude, web):  # noqa: F811
    env.images = {"3": [*PHOTOS[:2], "https://example.com/not-x.jpg"]}
    assert collect_then_send(env) == 0

    (issue,) = web.posts
    posts = {p["url"]: p for t in issue["topics"] for p in t["posts"]}
    assert posts["https://x.com/user3/status/3"]["images"] == PHOTOS[:2]
    assert "images" not in posts["https://x.com/user2/status/2"]
    check_golden("discord.json", json.dumps(env.discord, ensure_ascii=False, indent=2))
    (subject, body_text, body_html), = env.mails
    check_golden("mail-subject.txt", subject)
    assert WEB_LINK_TEXT in body_text and WEB_LINK_HTML.search(body_html)
    check_golden("mail.txt", body_text.replace(WEB_LINK_TEXT, ""))
    check_golden("mail.html", WEB_LINK_HTML.sub("", body_html))


def test_images_stored_as_null_are_left_out_of_the_issue():
    db = digest.open_memory_db()
    db.execute("INSERT INTO tweets (id, author, text, urls, images) VALUES ('1', 'user1', 'post 1', '[]', NULL)")
    rows = {r["id"]: r for r in db.execute("SELECT * FROM tweets")}
    trend = {"title": "見出し", "summary": "要約", "take": "所感", "tweet_ids": ["1"], "source_urls": []}
    issue = digest.build_issue([trend], rows, "stats", datetime(2026, 12, 19, 1, 0, tzinfo=timezone.utc))
    assert issue["topics"][0]["posts"] == [{"author": "user1", "url": "https://x.com/user1/status/1", "text": "post 1"}]
