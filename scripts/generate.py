#!/usr/bin/env python3
"""
Daily script + footage generator (replaces Make's Gemini and Pexels modules).

1. Picks today's topic from prompts/topics.txt with the same rotation Make used
   (day index mod 100, so the order continues seamlessly).
2. Fills __TOPIC__ in prompts/gemini_prompt.txt and asks Gemini for the JSON
   script; validates it and retries (up to 3 times) with the problems listed.
3. Finds one HD portrait Pexels clip per scene from Gemini's per-scene
   "queries", never reusing a clip listed in state/used_clips.txt.
4. Writes payload.json in exactly the shape Make sent (title, caption,
   hashtags, scenes[{text, clip, duration}]) so build_job.py works unchanged.

Env: GEMINI_API_KEY, PEXELS_API, optional GEMINI_MODEL (default gemini-2.5-flash),
     optional TOPIC_OVERRIDE (for tests).
"""

import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("CLIP_ORIENTATION", "portrait")
os.environ.setdefault("VIDEO_W", "1080")
os.environ.setdefault("VIDEO_H", "1920")
sys.path.insert(0, str(ROOT))
import fetch_clips  # noqa: E402  (reads the env above at import)

PROMPT = ROOT / "prompts" / "gemini_prompt.txt"
TOPICS = ROOT / "prompts" / "topics.txt"
USED = ROOT / "state" / "used_clips.txt"
HISTORY = ROOT / "state" / "history.jsonl"
KEYS = ["title", "description", "tags", "scene1", "scene2", "scene3", "scene4",
        "voiceover", "keywords", "queries"]
FALLBACKS = ["dark fog night", "old ruins mist", "stormy sea", "abandoned building",
             "candle dark room", "snowy mountains night"]


def todays_topic():
    override = os.environ.get("TOPIC_OVERRIDE", "").strip()
    if override:
        return override
    queue = ROOT / "state" / "topic_queue.txt"
    if queue.exists():
        items = [t.strip() for t in queue.read_text().splitlines() if t.strip()]
        if items:
            # live runs commit state/, so the next run gets the next topic
            queue.write_text("".join(t + "\n" for t in items[1:]))
            with TOPICS.open("a") as f:
                f.write(items[0] + "\n")
            return items[0]
    topics = [t.strip() for t in TOPICS.read_text().splitlines() if t.strip()]
    slot = int(time.time() // 43200)  # two videos a day -> rotate every 12 hours
    return topics[slot % len(topics)]


def ig_hashtags(tags, caption, limit=8):
    """'Lost City, Ancient Mystery' -> '#LostCity #AncientMystery' (only Instagram uses it).
    Skips tags already present in the caption; Instagram allows max 30 hashtags."""
    have = {h.lower() for h in re.findall(r"#(\w+)", caption)}
    parts = tags if isinstance(tags, list) else str(tags).split(",")
    out = []
    for t in parts:
        h = "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", str(t)))
        if h and h.lower() not in have and h.lower() not in {o.lower() for o in out}:
            out.append(h)
    return " ".join("#" + h for h in out[:limit])


def gemini(prompt_text):
    """Ask Gemini; on overload/outage fall back to a lighter free model."""
    main = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
    fallback = os.environ.get("GEMINI_FALLBACK_MODEL", "").strip() or "gemini-3.5-flash-lite"
    last = None
    for model in dict.fromkeys([main, fallback]):
        try:
            return _gemini_call(model, prompt_text)
        except RuntimeError as e:
            last = e
            print(f"[gen] {model} unavailable ({e}); trying fallback")
    raise SystemExit(f"[gen] Gemini failed on all models: {last}")


def _gemini_call(model, prompt_text):
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?"
           + urllib.parse.urlencode({"key": os.environ["GEMINI_API_KEY"]}))
    body = json.dumps({
        "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.9},
    }).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                resp = json.loads(r.read())
            return resp["candidates"][0]["content"]["parts"][0]["text"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:300]
            if e.code in (429, 500, 503) and attempt < 3:
                print(f"[gen] {model} HTTP {e.code}, retrying in {20 * (attempt + 1)}s")
                time.sleep(20 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {e.code}: {detail}")
        except (TimeoutError, urllib.error.URLError) as e:
            if attempt < 3:
                print(f"[gen] {model} network error ({e}), retrying")
                time.sleep(10)
                continue
            raise RuntimeError(f"unreachable: {e}")


def parse(raw):
    raw = raw.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw)
    return json.loads(raw)


def problems(d):
    out = []
    for k in KEYS:
        if k not in d or d[k] in ("", None, []):
            out.append(f"missing key {k}")
    if out:
        return out
    for k in KEYS[:-1]:
        if not isinstance(d[k], str):
            out.append(f"{k} must be a string")
        elif re.search(r"[\r\n\t]", d[k]):
            out.append(f"{k} contains a line break or tab")
    q = d["queries"]
    if not (isinstance(q, list) and len(q) == 4 and all(isinstance(x, str) and x.strip() for x in q)):
        out.append("queries must be an array of exactly 4 non-empty strings")
    s4 = d.get("scene4", "")
    if isinstance(s4, str):
        if "?" not in s4:
            out.append("scene4 must be a question")
        if "tell me in the comments" not in s4.lower():
            out.append("scene4 must end with: Tell me in the comments.")
        if len(s4.split()) > 15:
            out.append(f"scene4 has {len(s4.split())} words (max 15)")
    s1 = d.get("scene1", "")
    if isinstance(s1, str) and len(s1.split()) > 12:
        out.append(f"scene1 has {len(s1.split())} words (max 10)")
    if isinstance(d.get("title"), str) and len(d["title"]) > 100:
        out.append("title too long")
    return out


def write_script(topic):
    base = PROMPT.read_text().replace("__TOPIC__", topic)
    learn = ROOT / "prompts" / "learnings.txt"
    if learn.exists() and learn.read_text().strip():
        base += ("\n\nLESSONS FROM THIS CHANNEL'S OWN PERFORMANCE DATA (updated daily; follow them "
                 "unless they conflict with a LOCKED rule, LOCKED rules always win):\n"
                 + learn.read_text().strip())
    text, last = base, []
    for attempt in range(3):
        try:
            d = parse(gemini(text))
        except (json.JSONDecodeError, KeyError, IndexError) as e:
            last = [f"output was not valid JSON ({e})"]
        else:
            last = problems(d)
            if not last:
                return d
        print(f"[gen] attempt {attempt + 1} rejected: {'; '.join(last)}")
        text = base + "\n\nYOUR PREVIOUS ANSWER WAS REJECTED. Fix these problems: " + "; ".join(last)
    raise SystemExit(f"[gen] Gemini output still invalid after 3 attempts: {last}")


def clip_id(link):
    m = re.search(r"video-files/(\d+)/", link or "")
    return m.group(1) if m else link


def find_clip(queries, used_ids):
    for q in queries:
        q = (q or "").strip()
        if not q:
            continue
        try:
            vids = fetch_clips.pexels_search(q, per_page=30).get("videos", []) or []
        except Exception as e:  # network / rate limit: try the next query
            print(f"[gen] pexels error for '{q}': {e}")
            continue
        for v in vids:
            if str(v.get("id")) in used_ids:
                continue
            link = fetch_clips.pick_file(v)
            if link:
                return link, q
    return None, None


def main():
    for k in ("GEMINI_API_KEY", "PEXELS_API"):
        if not os.environ.get(k, "").strip():
            raise SystemExit(f"[gen] missing secret {k}")

    topic = todays_topic()
    print(f"[gen] topic: {topic}")
    d = write_script(topic)
    print(f"[gen] title: {d['title']}")

    used = set(USED.read_text().split()) if USED.exists() else set()
    kw = d["keywords"] if isinstance(d["keywords"], str) else " ".join(d["keywords"])
    scenes = []
    for i in range(4):
        link, q = find_clip([d["queries"][i], kw] + FALLBACKS, used)
        if not link:
            raise SystemExit(f"[gen] no clip found for scene {i + 1}")
        used.add(clip_id(link))
        scenes.append({"text": d[f"scene{i + 1}"], "clip": link, "duration": 6})
        print(f"[gen] scene {i + 1}: '{q}' -> clip {clip_id(link)}")

    payload = {"title": d["title"], "caption": d["description"],
               "hashtags": ig_hashtags(d["tags"], d["description"]),
               "scenes": scenes}
    Path("payload.json").write_text(json.dumps(payload, indent=2))
    Path("script.json").write_text(json.dumps({"topic": topic, **d}, indent=2))

    USED.parent.mkdir(exist_ok=True)
    USED.write_text("\n".join(sorted(used)) + "\n")
    with HISTORY.open("a") as f:
        f.write(json.dumps({"date": dt.date.today().isoformat(), "topic": topic,
                            "title": d["title"], "clips": [clip_id(s["clip"]) for s in scenes]}) + "\n")
    print("[gen] wrote payload.json, script.json, state/")


if __name__ == "__main__":
    main()
