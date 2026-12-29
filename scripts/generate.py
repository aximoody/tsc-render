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

import base64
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
FALLBACKS = ["old stone ruins mist", "dark misty forest", "stormy sea waves",
             "dark clouds mountains"]  # nature/ruins only: "dark fog night" returned city traffic


STOP = {"the", "of", "a", "an", "in", "at", "with", "and", "on", "from", "to", "its",
        "found", "shorts", "mount", "s"}


def similarity(a, b, common_only=False):
    """Word overlap 0..1. common_only drops proper nouns, so 'The frozen child mummy of
    Mount Aconcagua' and '... of Cerro El Plomo' count as the same story."""
    def words(t):
        w = re.findall(r"[A-Za-z]+", t)
        if common_only:
            w = [x for x in w if x[0].islower()]
        return {x.lower() for x in w} - STOP
    x, y = words(a), words(b)
    return len(x & y) / len(x | y) if x and y else 0.0


def recent_history(n):
    if not HISTORY.exists():
        return []
    return [json.loads(l) for l in HISTORY.read_text().splitlines() if l.strip()][-n:]


def pick_from_queue(items):
    """First queued topic that is not a near-copy of the last 14 videos. Meta stops
    paying pages that post template content in volume (rule added 17 Dec 2026)."""
    recent = [h.get("topic", "") for h in recent_history(14)]
    for t in items:
        clash = next((r for r in recent if similarity(t, r, common_only=True) >= 0.5), None)
        if not clash:
            return t
        print(f"[gen] topic '{t}' too close to recent '{clash}', postponed")
    return items[0]


def todays_topic():
    override = os.environ.get("TOPIC_OVERRIDE", "").strip()
    if override:
        return override
    queue = ROOT / "state" / "topic_queue.txt"
    if queue.exists():
        items = [t.strip() for t in queue.read_text().splitlines() if t.strip()]
        if items:
            # live runs commit state/, so the next run gets the next topic
            topic = pick_from_queue(items)
            items.remove(topic)
            queue.write_text("".join(t + "\n" for t in items))
            with TOPICS.open("a") as f:
                f.write(topic + "\n")
            return topic
    topics = [t.strip() for t in TOPICS.read_text().splitlines() if t.strip()]
    slot = int(time.time() // 86400)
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


def gemini(prompt_text, images=(), temperature=0.9):
    """Ask Gemini; on overload/outage fall back to a lighter free model."""
    main = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
    fallback = os.environ.get("GEMINI_FALLBACK_MODEL", "").strip() or "gemini-3.5-flash-lite"
    parts = [{"text": prompt_text}]
    for label, jpg in images:
        parts += [{"text": label}, {"inline_data": {"mime_type": "image/jpeg",
                                                    "data": base64.b64encode(jpg).decode()}}]
    last = None
    for model in dict.fromkeys([main, fallback]):
        try:
            return _gemini_call(model, parts, temperature)
        except RuntimeError as e:
            last = e
            print(f"[gen] {model} unavailable ({e}); trying fallback")
    raise SystemExit(f"[gen] Gemini failed on all models: {last}")


def _gemini_call(model, parts, temperature=0.9):
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?"
           + urllib.parse.urlencode({"key": os.environ["GEMINI_API_KEY"]}))
    body = json.dumps({
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"responseMimeType": "application/json",
                             "temperature": temperature},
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
    if isinstance(d.get("title"), str):
        if len(d["title"]) > 100:
            out.append("title too long")
        for h in recent_history(30):
            if similarity(d["title"], h.get("title", "")) >= 0.5:
                out.append(f"title is too similar to an earlier video ('{h['title']}'); lead with "
                           "a different detail that is unique to this case")
                break
    return out


def write_script(topic):
    base = PROMPT.read_text().replace("__TOPIC__", topic)
    learn = ROOT / "prompts" / "learnings.txt"
    if learn.exists() and learn.read_text().strip():
        base += ("\n\nLESSONS FROM THIS CHANNEL'S OWN PERFORMANCE DATA (updated daily; follow them "
                 "unless they conflict with a LOCKED rule, LOCKED rules always win. Lessons about a body, "
                 "corpse or remains apply only if this topic has one; never add one to a ship, "
                 "city or artifact story):\n"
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


VET_PROMPT = """You are the picture editor of a serious archaeology channel. For each scene
below you get numbered still frames of candidate stock clips. Pick the clip that best fits
the narration. No stock clip will show the actual find (a mummy, skeleton, artifact), so
judge PLACE and MOOD only: a clip of the right kind of place for this story is a good fit.
Story setting: {setting}
Reject a clip if it would look wrong, silly or off-tone to a viewer reading that line: pets,
cartoons, modern people, cars or buildings, tourists, bright cheerful scenes, a wrong
landscape or era.
"pick" is the best clip; "also_fit" lists every other clip number that also fits this story.
If no candidate fits, use -1 and suggest a better 2-4 word stock search phrase.

{scenes}

Respond with ONLY raw JSON: {{"picks": [{{"scene": 1, "pick": 3, "also_fit": [0, 5], "better_query": ""}}, ...]}}"""


def candidates(queries, used_ids, taken, limit=8):
    """Up to `limit` unused clips as (link, thumbnail url)."""
    out = []
    for q in queries:
        if not (q or "").strip():
            continue
        try:
            vids = fetch_clips.pexels_search(q.strip(), per_page=30).get("videos", []) or []
        except Exception as e:
            print(f"[gen] pexels error for '{q}': {e}")
            continue
        for v in vids:
            link = fetch_clips.pick_file(v)
            if not link or not v.get("image"):
                continue
            ids = {str(v.get("id")), clip_id(link)}
            if ids & used_ids or ids & taken:
                continue
            taken |= ids
            out.append((link, v["image"]))
            if len(out) >= limit:
                return out
    return out


def thumb(url):
    url = url.split("?")[0] + "?auto=compress&cs=tinysrgb&fit=crop&w=240&h=426"
    req = urllib.request.Request(url, headers={"User-Agent": "tsc-render/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def vet_clips(d, used_ids):
    """Gemini looks at the candidate clips and picks one per scene (two rounds).
    Without this, 'frozen mummy snow' returned a white dog playing in the snow.
    Returns {scene index: link}; scenes it could not settle are left out."""
    chosen, spare, taken = {}, [], set()
    queries = {i: [d["queries"][i]] for i in range(4)}
    for _ in range(2):
        todo = [i for i in range(4) if i not in chosen]
        if not todo:
            break
        cands, images, text = {}, [], []
        for i in todo:
            cands[i] = candidates(queries[i], used_ids, taken)
            text.append(f"Scene {i + 1}: {d[f'scene{i + 1}']}")
            for n, (_, img) in enumerate(cands[i]):
                try:
                    images.append((f"Scene {i + 1}, clip {n}:", thumb(img)))
                except Exception as e:
                    print(f"[gen] thumbnail failed: {e}")
        if not images:
            break
        ans = parse(gemini(VET_PROMPT.format(
            scenes="\n".join(text), setting=f"{d.get('title', '')} / {d['keywords']}"), images, 0.2))
        for p in ans.get("picks", []):
            i, n = int(p.get("scene", 0)) - 1, int(p.get("pick", -1))
            if i not in cands or i in chosen:
                continue
            spare += [cands[i][int(x)][0] for x in p.get("also_fit") or []
                      if 0 <= int(x) < len(cands[i]) and int(x) != n]
            if 0 <= n < len(cands[i]):
                chosen[i] = cands[i][n][0]
            else:
                print(f"[gen] scene {i + 1}: no fitting clip for {queries[i]}")
                queries[i] = [d["keywords"], p.get("better_query") or ""]
        # a second good shot of the right place beats an unrelated clip
        for i in [i for i in range(4) if i not in chosen]:
            if spare:
                chosen[i] = spare.pop(0)
                print(f"[gen] scene {i + 1}: using another approved clip")
    return chosen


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
    vetted, picks = True, {}
    try:
        picks = vet_clips({**d, "keywords": kw}, used)
    except (Exception, SystemExit) as e:  # never lose the day's video over this
        vetted = False
        print(f"[gen] clip check skipped: {e}")
    for i in range(4):
        if i in picks:
            link, q = picks[i], "checked by Gemini"
        else:  # nothing approved: the story's own setting first
            link, q = find_clip(([kw] if vetted else [d["queries"][i], kw]) + FALLBACKS, used)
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
