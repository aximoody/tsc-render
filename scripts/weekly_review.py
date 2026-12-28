#!/usr/bin/env python3
"""
Weekly self-review for TheSecretCodex Shorts.

1. Pulls the last N days of per-video numbers from YouTube
   (Data API v3 for titles/likes/comments, Analytics API v2 for views,
   watch time, average view %, subscribers gained).
2. Asks Gemini what worked, what did not, and how prompts/gemini_prompt.txt
   should change.
3. Writes reports/<date>.md (+ .json raw data) and, if Gemini proposes a
   valid change, rewrites prompts/gemini_prompt.txt. The workflow then opens
   a PR; nothing reaches the live pipeline until a human merges it.

Guardrail: any text between a line "<<<LOCKED" and a line "LOCKED>>>" in the
prompt (output format, topic rotation, the closing-question rule) must come
back byte-identical, otherwise the proposed prompt is rejected and only the
report is committed. This keeps Make's parsing from ever breaking.

Env (GitHub secrets):
  YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN   Google OAuth (read-only)
  GEMINI_API_KEY                                     Google AI Studio key
  GEMINI_MODEL   optional, default gemini-2.5-flash
  REVIEW_DAYS    optional, default 28

Offline test:  python3 scripts/weekly_review.py --fixture tests/fixture.json --no-gemini
"""

import argparse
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
PROMPT_PATH = ROOT / "prompts" / "gemini_prompt.txt"
REPORTS = ROOT / "reports"
LOCK_RE = re.compile(r"^<<<LOCKED\s*$(.*?)^LOCKED>>>\s*$", re.S | re.M)


# ---------------------------------------------------------------- http utils

def http_json(url, data=None, headers=None, form=False, fatal=True):
    body = None
    headers = dict(headers or {})
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:800]
        msg = f"[weekly] HTTP {e.code} for {url.split('?')[0]}\n{detail}"
        if not fatal:
            print(msg)
            return {"error": f"HTTP {e.code}"}
        raise SystemExit(msg)


def env(name, required=True, default=""):
    v = os.environ.get(name, "").strip() or default
    if required and not v:
        raise SystemExit(f"[weekly] missing secret/env {name} (see docs/WEEKLY_SETUP.md)")
    return v


# ------------------------------------------------------------------- YouTube

def access_token():
    tok = http_json("https://oauth2.googleapis.com/token", {
        "client_id": env("YT_CLIENT_ID"),
        "client_secret": env("YT_CLIENT_SECRET"),
        "refresh_token": env("YT_REFRESH_TOKEN"),
        "grant_type": "refresh_token",
    }, form=True)
    return tok["access_token"]


def yt_get(path, token, **params):
    url = f"https://www.googleapis.com/youtube/v3/{path}?" + urllib.parse.urlencode(params)
    return http_json(url, headers={"Authorization": f"Bearer {token}"})


def iso_dur_seconds(s):
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return None
    h, mi, se = (int(x or 0) for x in m.groups())
    return h * 3600 + mi * 60 + se


def fetch_youtube(days):
    token = access_token()
    ch = yt_get("channels", token, part="contentDetails,statistics,snippet", mine="true")
    if not ch.get("items"):
        raise SystemExit("[weekly] OAuth account has no YouTube channel (wrong Google account?)")
    channel = ch["items"][0]
    uploads = channel["contentDetails"]["relatedPlaylists"]["uploads"]

    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    ids, page = [], None
    while True:
        params = dict(part="contentDetails", playlistId=uploads, maxResults=50)
        if page:
            params["pageToken"] = page
        pl = yt_get("playlistItems", token, **params)
        stop = False
        for it in pl.get("items", []):
            pub = it["contentDetails"].get("videoPublishedAt")
            if pub and dt.datetime.fromisoformat(pub.replace("Z", "+00:00")) < since:
                stop = True
                break
            ids.append(it["contentDetails"]["videoId"])
        page = pl.get("nextPageToken")
        if stop or not page:
            break

    videos = {}
    for i in range(0, len(ids), 50):
        vs = yt_get("videos", token, part="snippet,statistics,contentDetails",
                    id=",".join(ids[i:i + 50]))
        for v in vs.get("items", []):
            st = v.get("statistics", {})
            videos[v["id"]] = {
                "id": v["id"],
                "title": v["snippet"]["title"],
                "published": v["snippet"]["publishedAt"][:10],
                "length_s": iso_dur_seconds(v["contentDetails"].get("duration")),
                "description": v["snippet"].get("description", "")[:600],
                "views_total": int(st.get("viewCount", 0)),
                "likes_total": int(st.get("likeCount", 0)),
                "comments_total": int(st.get("commentCount", 0)),
            }

    # Analytics (lags ~2-3 days; missing rows simply stay None)
    if ids:
        end = dt.date.today()
        start = end - dt.timedelta(days=days)
        rep = http_json(
            "https://youtubeanalytics.googleapis.com/v2/reports?" + urllib.parse.urlencode({
                "ids": "channel==MINE",
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "metrics": "views,estimatedMinutesWatched,averageViewDuration,"
                           "averageViewPercentage,likes,comments,shares,subscribersGained",
                "dimensions": "video",
                "filters": "video==" + ",".join(ids[:200]),
                "sort": "-views",
                "maxResults": 200,
            }),
            headers={"Authorization": f"Bearer {token}"})
        cols = [c["name"] for c in rep.get("columnHeaders", [])]
        for row in rep.get("rows", []) or []:
            rec = dict(zip(cols, row))
            v = videos.get(rec.pop("video"))
            if v:
                v.update(rec)

    return {
        "channel": channel["snippet"]["title"],
        "subscribers": int(channel["statistics"].get("subscriberCount", 0)),
        "days": days,
        "videos": sorted(videos.values(), key=lambda v: v.get("views", v["views_total"]), reverse=True),
    }



# ------------------------------------------------------------------ Facebook

def fb_get(path, **params):
    ver = env("FB_GRAPH_VERSION", required=False, default="v23.0")
    params["access_token"] = env("FB_PAGE_TOKEN")
    url = f"https://graph.facebook.com/{ver}/{path}?" + urllib.parse.urlencode(params)
    return http_json(url)


def _first_value(metric):
    vals = metric.get("values") or [{}]
    return vals[0].get("value")


def fetch_facebook(days):
    """Per-reel numbers for the Page's Reels from the last `days` days."""
    page_id = env("FB_PAGE_ID")
    page = fb_get(page_id, fields="name,followers_count,fan_count")
    since = int((dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).timestamp())
    reels, after = [], None
    while True:
        params = dict(fields="id,description,created_time,length,permalink_url",
                      since=since, limit=50)
        if after:
            params["after"] = after
        res = fb_get(f"{page_id}/video_reels", **params)
        reels += res.get("data", [])
        after = (res.get("paging") or {}).get("cursors", {}).get("after")
        if not after or not (res.get("paging") or {}).get("next"):
            break

    out = []
    for r in reels:
        ver = env("FB_GRAPH_VERSION", required=False, default="v23.0")
        url = (f"https://graph.facebook.com/{ver}/{r['id']}/video_insights?"
               + urllib.parse.urlencode({"access_token": env("FB_PAGE_TOKEN")}))
        ins = http_json(url, fatal=False)
        metrics = {m["name"]: _first_value(m) for m in ins.get("data", [])}
        out.append({
            "id": r["id"],
            "published": (r.get("created_time") or "")[:10],
            "created_time": r.get("created_time") or "",
            "length_s": r.get("length"),
            "title": (r.get("description") or "").split("#")[0].strip()[:80] or r["id"],
            "url": r.get("permalink_url"),
            "insights": metrics,
            "insights_error": ins.get("error"),
        })
    out.sort(key=lambda v: fb_plays(v) or 0, reverse=True)
    return {"page": page.get("name"), "followers": page.get("followers_count") or page.get("fan_count"),
            "days": days, "reels": out}


def fb_plays(v):
    m = v.get("insights", {})
    for k in ("fb_reels_total_plays", "blue_reels_play_count", "post_video_views"):
        if isinstance(m.get(k), (int, float)):
            return m[k]
    return None


def fb_sum(val):
    """Insight values are numbers or {type: count} dicts; return a number."""
    if isinstance(val, dict):
        return sum(x for x in val.values() if isinstance(x, (int, float)))
    return val


def fb_table(fb):
    rows = ["| Reel | Date | Len s | Plays | Reach | Avg watch s | Reactions | Social actions | Follows |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for v in fb["reels"]:
        m = v["insights"]
        def g(val, fmt="{}"):
            return "–" if val is None else fmt.format(val)
        avg_ms = m.get("post_video_avg_time_watched")
        rows.append(
            f"| [{v['title'][:55]}]({v.get('url') or ''}) | {v['published']} | {g(v.get('length_s'), '{:.0f}')} | "
            f"{g(fb_plays(v))} | {g(m.get('post_impressions_unique'))} | "
            f"{g(avg_ms / 1000 if isinstance(avg_ms, (int, float)) else None, '{:.1f}')} | "
            f"{g(fb_sum(m.get('post_video_likes_by_reaction_type')))} | "
            f"{g(fb_sum(m.get('post_video_social_actions')))} | {g(m.get('post_video_followers'))} |")
    return "\n".join(rows)


# -------------------------------------------------------------------- report

def engagement(v):
    views = v.get("views") or v.get("views_total") or 0
    inter = (v.get("likes") or v.get("likes_total") or 0) + (v.get("comments") or v.get("comments_total") or 0)
    return round(100 * inter / views, 2) if views else 0.0


def table(data):
    rows = ["| Video | Date | Views | Avg view % | Avg view s | Likes | Comments | Subs + | Eng. % |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for v in data["videos"]:
        def g(k, alt=None, fmt="{}"):
            val = v.get(k, v.get(alt) if alt else None)
            return "–" if val is None else fmt.format(val)
        rows.append(
            f"| [{v['title'][:60]}](https://youtu.be/{v['id']}) | {v['published']} | "
            f"{g('views', 'views_total')} | {g('averageViewPercentage', fmt='{:.0f}')} | "
            f"{g('averageViewDuration')} | {g('likes', 'likes_total')} | "
            f"{g('comments', 'comments_total')} | {g('subscribersGained')} | {engagement(v)} |")
    return "\n".join(rows)


# -------------------------------------------------------------------- Gemini

INSTRUCTIONS = """You are the growth analyst for "TheSecretCodex", an automated English
short-video channel: two ~20 s unsolved-mystery videos per day (04:00 and 16:00 TR), posted to YouTube Shorts and
Facebook Reels (same file), stock footage, TTS narration, burned-in captions, closing
open-ended question. The owner's goal is maximum views; Facebook currently drives most views.

You get (A) the last {days} days of per-video stats ("videos" = YouTube, "facebook.reels" =
Facebook; either may be missing) and (B) the current Gemini prompt
that writes every script, title and description.

Do this:
1. Find what separates the top videos from the bottom ones: topic type, title
   wording, hook (first sentence), length, average view percentage, likes,
   comments, subscribers gained; on Facebook plays, reach, average watch time, reactions.
   Be concrete and cite video titles and numbers. Compare platforms where both exist.
   With fewer than 6 videos or under 1000 total views, say the data is too thin
   and propose at most one small change.
2. Propose at most 3 SMALL, targeted edits to the prompt that should lift
   views first (retention / average watch time drive distribution), then comments, then followers. Each edit needs
   a reason tied to the data.
3. Return the full revised prompt. Rules for it:
   - Every block between a line "<<<LOCKED" and a line "LOCKED>>>" must be copied
     back byte-for-byte, including the marker lines.
   - Keep placeholders such as __TOPIC__ or {{...}} exactly unchanged.
   - Do not change the output format, field names or language (English).
   - If nothing should change, return the prompt unchanged.

Reply as JSON: {{"analysis_markdown": str, "changes": [{{"edit": str, "reason": str}}],
"new_prompt": str}}. Write analysis_markdown in Turkish (the owner reads Turkish);
keep the prompt itself in English.

(A) STATS
{stats}

(B) CURRENT PROMPT
{prompt}
"""


def ask_gemini(data, prompt):
    model = env("GEMINI_MODEL", required=False, default="gemini-2.5-flash")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?"
           + urllib.parse.urlencode({"key": env("GEMINI_API_KEY")}))
    text = INSTRUCTIONS.format(days=data["days"], stats=json.dumps(data, indent=1),
                               prompt=prompt or "(no prompt file yet)")
    resp = http_json(url, {
        "contents": [{"role": "user", "parts": [{"text": text}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4},
    })
    raw = resp["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(raw)


def locked_blocks(s):
    return LOCK_RE.findall(s or "")


def validate(old, new):
    """Return None if new prompt is acceptable, else the reason it was rejected."""
    if not new or not new.strip():
        return "empty prompt"
    if locked_blocks(old) != locked_blocks(new):
        return "a LOCKED block was changed or removed"
    var = r"\{\{.*?\}\}|__[A-Z]+__"
    if sorted(set(re.findall(var, old))) != sorted(set(re.findall(var, new))):
        return "template placeholders ({{...}} or __TOPIC__) changed"
    ratio = len(new) / max(len(old), 1)
    if not 0.7 <= ratio <= 1.3:
        return f"length changed too much (x{ratio:.2f})"
    return None


# ---------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", help="use saved stats JSON instead of calling YouTube")
    ap.add_argument("--no-gemini", action="store_true", help="skip the Gemini step")
    args = ap.parse_args()

    days = int(env("REVIEW_DAYS", required=False, default="28"))
    if args.fixture:
        data = json.loads(Path(args.fixture).read_text())
    else:
        has_yt = all(os.environ.get(k, "").strip() for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN"))
        has_fb = all(os.environ.get(k, "").strip() for k in ("FB_PAGE_ID", "FB_PAGE_TOKEN"))
        if not (has_yt or has_fb):
            raise SystemExit("[weekly] neither YouTube nor Facebook secrets are set (docs/WEEKLY_SETUP.md)")
        data = fetch_youtube(days) if has_yt else {"channel": "(YouTube not connected)", "days": days, "videos": []}
        if has_fb:
            data["facebook"] = fetch_facebook(days)
    data.setdefault("videos", [])
    fb = data.get("facebook")
    print(f"[weekly] YouTube: {len(data['videos'])} videos; Facebook: "
          f"{len(fb['reels']) if fb else 'not connected'} reels; last {data['days']} days")

    today = dt.date.today().isoformat()
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"{today}.json").write_text(json.dumps(data, indent=2))

    old_prompt = PROMPT_PATH.read_text() if PROMPT_PATH.exists() else ""
    analysis, changes, verdict = "_Gemini adımı atlandı._", [], "no prompt change"

    if not args.no_gemini:
        g = ask_gemini(data, old_prompt)
        analysis = g.get("analysis_markdown", "").strip() or "_(boş analiz)_"
        changes = g.get("changes", [])
        new_prompt = g.get("new_prompt", "")
        if not old_prompt:
            verdict = "prompts/gemini_prompt.txt does not exist yet; report only"
        elif new_prompt.strip() == old_prompt.strip():
            verdict = "Gemini proposed no prompt change"
        else:
            why = validate(old_prompt, new_prompt)
            if why:
                verdict = f"proposed prompt REJECTED by guardrail: {why}"
            else:
                PROMPT_PATH.write_text(new_prompt.rstrip() + "\n")
                verdict = "prompt updated (see diff in this PR)"

    change_md = "\n".join(f"- **{c.get('edit', '')}** — {c.get('reason', '')}" for c in changes) or "- (yok)"
    report = (f"# Haftalık rapor — {today}\n\n"
              f"Kanal: **{data.get('channel', '?')}** · Abone: {data.get('subscribers', '?')} · "
              f"Son {data['days']} gün · {len(data['videos'])} video\n\n"
              f"**Sonuç:** {verdict}\n\n## Analiz\n\n{analysis}\n\n"
              f"## Önerilen değişiklikler\n\n{change_md}\n\n## YouTube\n\n"
              f"{table(data) if data['videos'] else '_YouTube bağlı değil ya da video yok._'}\n"
              + (f"\n## Facebook Reels — {fb.get('page')} · Takipçi: {fb.get('followers')}\n\n{fb_table(fb)}\n"
                 if fb else ""))
    (REPORTS / f"{today}.md").write_text(report)

    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"date={today}\nreport=reports/{today}.md\n")
    print(f"[weekly] {verdict}\n[weekly] wrote reports/{today}.md")


if __name__ == "__main__":
    main()
