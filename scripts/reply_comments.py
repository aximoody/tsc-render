#!/usr/bin/env python3
"""
Facebook comment replies (free: Graph API + Gemini free tier).

For the Page's reels from the last REPLY_DAYS days, finds top-level comments the
Page has not answered yet, asks Gemini for short, natural replies (or SKIP for
spam/abuse/off-topic), posts them as the Page and likes the comment.

Safety: max REPLY_LIMIT replies per run, never the same reply twice, no links,
no promo, replied comment ids remembered in state/replied_comments.txt.
REPLY_MODE=dry (default) only prints; REPLY_MODE=live posts.

Env: FB_PAGE_ID, FB_PAGE_TOKEN, GEMINI_API_KEY, GEMINI_MODEL, REPLY_MODE,
     REPLY_LIMIT (default 15), REPLY_DAYS (default 7)
"""

import datetime as dt
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "state" / "replied_comments.txt"
VER = os.environ.get("FB_GRAPH_VERSION", "v23.0")
PAGE = os.environ.get("FB_PAGE_ID", "").strip()
TOKEN = os.environ.get("FB_PAGE_TOKEN", "").strip()
LIVE = os.environ.get("REPLY_MODE", "dry").strip() == "live"
LIMIT = int(os.environ.get("REPLY_LIMIT", "15"))
DAYS = int(os.environ.get("REPLY_DAYS", "7"))


def graph(path, method="GET", **params):
    params["access_token"] = TOKEN
    url = f"https://graph.facebook.com/{VER}/{path}"
    data = None
    if method == "GET":
        url += "?" + urllib.parse.urlencode(params)
    else:
        data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:400]
        raise RuntimeError(f"Graph {method} {path.split('?')[0]}: HTTP {e.code} {detail}")


def pending_comments(replied):
    since = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=DAYS)).timestamp())
    reels = graph(f"{PAGE}/video_reels", fields="id,description,created_time",
                  since=since, limit=25).get("data", [])
    out = []
    for r in reels:
        res = graph(f"{r['id']}/comments", filter="toplevel", order="reverse_chronological",
                    limit=50, fields="id,message,from{id,name},created_time,"
                                     "comments.limit(20){from{id}}")
        for c in res.get("data", []):
            if c["id"] in replied or not (c.get("message") or "").strip():
                continue
            if (c.get("from") or {}).get("id") == PAGE:
                continue  # our own comment
            answers = (c.get("comments") or {}).get("data", [])
            if any((a.get("from") or {}).get("id") == PAGE for a in answers):
                replied.add(c["id"])  # already answered by hand
                continue
            out.append({"id": c["id"], "video": (r.get("description") or "")[:200],
                        "comment": c["message"][:500]})
    return out


QUEUE = ROOT / "state" / "topic_queue.txt"
OPENER_DAYS = 2


def next_topic():
    if QUEUE.exists():
        for t in QUEUE.read_text().splitlines():
            if t.strip():
                return t.strip()
    return ""


def post_openers():
    """Page's own first comment on each new reel: teases the next case and asks for
    a follow (41k viewers/month but ~2 follows/day: the follow ask has to be explicit
    and give a reason). One per reel, detected via the Page's own top-level comment."""
    since = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=OPENER_DAYS)).timestamp())
    reels = graph(f"{PAGE}/video_reels", fields="id,created_time", since=since,
                  limit=10).get("data", [])
    topic = next_topic()
    text = (f"Next case: {topic}. Follow the page so it shows up in your feed."
            if topic else "A new unsolved case every day. Follow the page so the next one "
                          "shows up in your feed.")
    posted = 0
    for r in reels:
        res = graph(f"{r['id']}/comments", filter="toplevel", limit=100, fields="from{id}")
        if any((c.get("from") or {}).get("id") == PAGE for c in res.get("data", [])):
            continue
        print(f"[opener] {r['id']}: {text}")
        if LIVE:
            try:
                graph(f"{r['id']}/comments", "POST", message=text)
                posted += 1
            except RuntimeError as e:
                print(f"  (opener failed: {e})")
    print(f"[opener] posted {posted}")


PROMPT = """You manage the Facebook page of "The Secret Codex", a channel of short videos
about real unsolved historical and archaeological mysteries. Each video ends by asking
viewers for their own theory. Write a reply to each viewer comment below.

Rules for every reply:
- 1 or 2 short sentences, warm and human, like the creator answering a fan.
- React to what THEY said: their theory, joke, question or feeling. Never generic
  ("Thanks for watching!"). Vary wording; no two replies may start the same way.
- When natural, end with one short question that invites them to reply again.
- Reply in the commenter's language.
- Never invent facts. Only mention facts that appear in the video caption, or say
  experts still debate it. If they ask something you cannot answer from the caption,
  say it is still debated and ask what they think.
- No links, no hashtags, no "subscribe/follow", no emojis beyond at most one.
- Return "SKIP" for spam, ads, scams, links, hate, insults, sexual content, politics,
  or anything you should not engage with. Emoji-only or one-word praise: a very short
  thank-you reply is fine.

COMMENTS (JSON):
{items}

Respond with ONLY raw JSON: {{"replies": [{{"id": "<comment id>", "reply": "<text or SKIP>"}}]}}"""


def main():
    if not (PAGE and TOKEN):
        print("[reply] FB secrets missing, skipping")
        return
    try:
        post_openers()
    except RuntimeError as e:
        print(f"[opener] skipped: {e}")
    replied = set(STATE.read_text().split()) if STATE.exists() else set()
    items = pending_comments(replied)[:LIMIT]
    print(f"[reply] {len(items)} comment(s) to answer (mode={'live' if LIVE else 'dry'})")
    if not items:
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text("\n".join(sorted(replied)) + ("\n" if replied else ""))
        return

    sys.path.insert(0, str(ROOT / "scripts"))
    from generate import gemini, parse  # noqa: E402
    d = parse(gemini(PROMPT.format(items=json.dumps(items, ensure_ascii=False, indent=1))))
    by_id = {r.get("id"): str(r.get("reply", "")).strip() for r in d.get("replies", [])}

    seen, done = set(), 0
    for it in items:
        text = re.sub(r"\s+", " ", by_id.get(it["id"], "")).strip()
        bad = (not text or text.upper() == "SKIP" or re.search(r"https?://|www\.|#", text)
               or len(text) > 300 or text.lower() in seen)
        print(f"- {it['comment'][:80]!r}\n  -> {'(skip)' if bad else text}")
        if bad:
            replied.add(it["id"])  # do not ask again tomorrow
            continue
        seen.add(text.lower())
        if LIVE:
            try:
                graph(f"{it['id']}/comments", "POST", message=text)
                try:
                    graph(f"{it['id']}/likes", "POST")
                except RuntimeError as e:
                    print(f"  (like failed: {e})")
                done += 1
            except RuntimeError as e:
                print(f"  (reply failed: {e})")
                continue
        replied.add(it["id"])

    if LIVE:
        STATE.parent.mkdir(exist_ok=True)
        STATE.write_text("\n".join(sorted(replied)) + "\n")
    print(f"[reply] posted {done} repl{'y' if done == 1 else 'ies'}")


if __name__ == "__main__":
    main()
