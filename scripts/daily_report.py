#!/usr/bin/env python3
"""
Daily review loop (runs every morning after daily-short). Free: GitHub API,
public YouTube RSS, Gemini free tier.

1. Health check: today's daily-short run, release, YouTube upload.
2. Metrics: snapshots views/likes of the last 15 videos into state/metrics.jsonl
   (history builds up every day -> 24h views, growth per video).
3. Joins each video with its script (script.json / job.json from the release),
   cached in state/videos.json.
4. Gemini reviews yesterday's video against the channel history and returns a
   Turkish report + up to 8 English "lessons" + one experiment for tomorrow.
5. Lessons are written to prompts/learnings.txt, which scripts/generate.py
   appends to the script prompt (LOCKED rules always win) -> closed loop.
6. Report is posted as a comment on the "Günlük rapor" issue (emailed by GitHub).

Env: GH_TOKEN, GITHUB_REPOSITORY, YT_CHANNEL_ID, GEMINI_API_KEY, GEMINI_MODEL,
     REPORT_DRY=1 (print only, no writes)
"""

import datetime as dt
import json
import os
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = os.environ["GITHUB_REPOSITORY"]
CHANNEL = os.environ.get("YT_CHANNEL_ID", "UC0WcqjpqDsea0NlWDqfsuxg")
DRY = bool(os.environ.get("REPORT_DRY"))
NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.date().isoformat()
ISSUE_TITLE = "Günlük rapor"
METRICS = ROOT / "state" / "metrics.jsonl"
VIDEOS = ROOT / "state" / "videos.json"
LEARN = ROOT / "prompts" / "learnings.txt"
TOPICS = ROOT / "prompts" / "topics.txt"
QUEUE = ROOT / "state" / "topic_queue.txt"
RESUME = "2026-12-30"  # production paused on 29 Dec 2026, resumed on this date (TR)
YT_RESUME = "2027-01-02"  # Make quota (YouTube upload) resets 1 Jan 2027 10:51 TR
QUEUE_LEN = 14  # two weeks; near-copies of recent videos get postponed


def gh(*args, parse=True):
    out = subprocess.run(["gh", *args], capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(out.stderr.strip())
    return json.loads(out.stdout) if parse else out.stdout


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower().replace("#shorts", ""))


def ts(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------------------------------------------------------------- data
def youtube_rss():
    import time
    for attempt in range(5):
        try:
            with urllib.request.urlopen(
                    f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}", timeout=30) as r:
                root = ET.fromstring(r.read())
            break
        except Exception as e:  # YouTube's feed returns 503/404 now and then
            if attempt == 4:
                raise RuntimeError(f"YouTube RSS erişilemedi: {e}")
            print(f"[report] YouTube RSS failed ({e}), retry in 30s")
            time.sleep(30)
    ns = {"a": "http://www.w3.org/2005/Atom", "m": "http://search.yahoo.com/mrss/",
          "yt": "http://www.youtube.com/xml/schemas/2015"}
    vids = []
    for e in root.findall("a:entry", ns):
        st = e.find("m:group/m:community/m:statistics", ns)
        rt = e.find("m:group/m:community/m:starRating", ns)
        vids.append({
            "id": e.findtext("yt:videoId", "", ns),
            "title": e.findtext("a:title", "", ns),
            "published": e.findtext("a:published", "", ns),
            "url": e.find("a:link", ns).get("href"),
            "views": int(st.get("views", 0)) if st is not None else 0,
            "likes": int(rt.get("count", 0)) if rt is not None else 0,
        })
    return vids


def attach_scripts(vids):
    """Join videos with their release script; cache in state/videos.json."""
    cache = json.loads(VIDEOS.read_text()) if VIDEOS.exists() else {}
    missing = [v for v in vids if v["id"] not in cache]
    if missing:
        rels = gh("api", f"repos/{REPO}/releases?per_page=40")
        for v in missing:
            key = norm(v["title"])[:24]
            rel = next((r for r in rels if key and key in norm(r.get("body"))), None)
            info = {"title": v["title"], "published": v["published"]}
            if rel:
                for name in ("script.json", "job.json"):
                    if any(a["name"] == name for a in rel.get("assets", [])):
                        try:
                            d = json.loads(gh("release", "download", rel["tag_name"], "-R", REPO,
                                              "-p", name, "-O", "-", parse=False))
                        except Exception:
                            continue
                        if name == "script.json":
                            info.update({k: d.get(k) for k in
                                         ("topic", "scene1", "scene2", "scene3", "scene4",
                                          "voiceover", "queries")})
                        else:
                            sc = [s for s in d.get("scenes", []) if not s.get("cta")]
                            info.update({f"scene{i + 1}": s.get("text") for i, s in
                                         enumerate(sc[:4])})
                        break
            cache[v["id"]] = info
    for v in vids:
        v.update({k: val for k, val in cache[v["id"]].items() if k not in v})
    return cache


def snapshot(vids):
    rows = [json.loads(l) for l in METRICS.read_text().splitlines()] if METRICS.exists() else []
    new = [{"t": NOW.isoformat(timespec="minutes"), "id": v["id"], "views": v["views"],
            "likes": v["likes"]} for v in vids]
    hist = {}
    for r in rows + new:
        hist.setdefault(r["id"], []).append(r)
    for v in vids:
        pub = ts(v["published"])
        v["age_h"] = round((NOW - pub).total_seconds() / 3600)
        snaps = hist.get(v["id"], [])
        near24 = [s for s in snaps if 18 <= (ts(s["t"]) - pub).total_seconds() / 3600 <= 36]
        if near24:
            v["views_24h"] = near24[0]["views"]
        if len(snaps) >= 2:
            v["views_gain_last_day"] = snaps[-1]["views"] - snaps[-2]["views"]
    return new


def retention(graph, length):
    """FB retention graph (share of viewers still watching per interval) ->
    % still watching at 3 s, at the halfway point and at the end."""
    if not isinstance(graph, dict) or not graph:
        return None
    pts = sorted((int(k), float(v)) for k, v in graph.items() if str(k).isdigit())
    if not pts:
        return None
    last = pts[-1][0] or 1
    def at(frac):
        k = round(frac * last)
        return round(100 * min(pts, key=lambda p: abs(p[0] - k))[1])
    sec3 = (3 / length) if isinstance(length, (int, float)) and length else 0.12
    return {"at_3s": at(min(sec3, 1)), "half": at(0.5), "end": at(1.0)}


def facebook():
    """Last 30 days of Page reels via Graph API (None if FB secrets are missing)."""
    if not os.environ.get("FB_PAGE_TOKEN", "").strip():
        return None
    sys.path.insert(0, str(ROOT / "scripts"))
    from weekly_review import fetch_facebook, fb_plays, fb_sum  # noqa: E402
    fb = fetch_facebook(60)
    print("[report] FB insight metrics:", sorted({k for v in fb["reels"] for k in v["insights"]}))
    reels, watch_s = [], 0.0
    cutoff = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    for v in fb["reels"]:
        m = v["insights"]
        total = m.get("post_video_view_time")  # ms, all views
        if isinstance(total, (int, float)):
            watch_s += total / 1000
        elif isinstance(m.get("post_video_avg_time_watched"), (int, float)) and fb_plays(v):
            watch_s += m["post_video_avg_time_watched"] / 1000 * fb_plays(v)
        if v["published"] < cutoff:
            continue
        avg = m.get("post_video_avg_time_watched")
        reels.append({"published": v["published"], "created": v.get("created_time", ""),
                      "title": v["title"], "url": v.get("url"),
                      "plays": fb_plays(v), "reach": m.get("post_impressions_unique"),
                      "avg_watch_s": round(avg / 1000, 1) if isinstance(avg, (int, float)) else None,
                      "length_s": v.get("length_s"),
                      "reactions": fb_sum(m.get("post_video_likes_by_reaction_type")),
                      "follows": m.get("post_video_followers"),
                      "retention": retention(m.get("post_video_retention_graph"), v.get("length_s"))})
    reels.sort(key=lambda r: r["published"], reverse=True)
    return {"followers": fb.get("followers"), "reels": reels,
            "watch_min_60d": round(watch_s / 60)}


MONEY = ROOT / "state" / "fb_followers.jsonl"
# Facebook "Content Monetization" waitlist (read from the Page's Monetization page, 2026-12):
# 10,000 followers + 150,000 unique views in the last 28 days (+ 3 reels/90 days, age 90 days, met)
GOAL_FOLLOWERS, GOAL_VIEWS28 = 10000, 150000


def monetization(fb):
    """Progress towards Facebook's ad-revenue thresholds, with a simple ETA."""
    rows = [json.loads(x) for x in MONEY.read_text().splitlines()] if MONEY.exists() else []
    rows = [r for r in rows if r["date"] != TODAY] + [
        {"date": TODAY, "followers": fb["followers"], "watch_min_60d": fb["watch_min_60d"]}]
    MONEY.write_text("".join(json.dumps(r) + "\n" for r in rows[-400:]))
    f = fb["followers"] or 0
    # page-level unique views are no longer in the Graph API; reel plays are the closest proxy
    cut = (dt.date.fromisoformat(TODAY) - dt.timedelta(days=28)).isoformat()
    v, label = sum(r["plays"] or 0 for r in fb["reels"] if r["published"] >= cut), "oynatma (yaklaşık)"
    rows[-1]["views_28d"] = v
    MONEY.write_text("".join(json.dumps(r) + "\n" for r in rows[-400:]))
    eta, per_day = None, None
    old = next((r for r in rows if r["date"] <= (dt.date.fromisoformat(TODAY)
                                                - dt.timedelta(days=7)).isoformat()), None)
    if old is None and len(rows) > 1:
        old = rows[0]
    if old and old["date"] != TODAY:
        days = (dt.date.fromisoformat(TODAY) - dt.date.fromisoformat(old["date"])).days
        per_day = (f - (old["followers"] or 0)) / days
        eta = int((GOAL_FOLLOWERS - f) / per_day) if per_day > 0 else None
        if eta and eta > 3650:
            eta = None  # "10+ years" is not a useful forecast
    return {"followers": f, "views28": v, "watch60": fb["watch_min_60d"],
            "per_day": per_day, "eta": eta}


def n(x):
    """Turkish thousands separator: 31847 -> 31.847"""
    return "—" if x is None else f"{x:,}".replace(",", ".")


def bar(frac, width=10):
    k = max(0, min(width, round(frac * width)))
    return "🟩" * k + "⬜" * (width - k)


# ---------------------------------------------------------------- checks
def health(vids):
    ok, lines = True, []
    runs = gh("api", f"repos/{REPO}/actions/workflows/daily.yml/runs?per_page=5&event=schedule")
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    run = next((r for r in runs.get("workflow_runs", []) if r["created_at"] >= since), None)
    if not run:
        lines.append("⚠️ Son 24 saatte zamanlanmış `daily-short` çalışması yok (release'e bakılıyor).")
    elif run["conclusion"] != "success":
        ok = False
        lines.append(f"❌ `daily-short` başarısız: {run['conclusion']} ([log]({run['html_url']}))")
    else:
        lines.append(f"✅ `daily-short` başarılı ([log]({run['html_url']}))")

    rels = gh("api", f"repos/{REPO}/releases?per_page=5")
    rel = next((r for r in rels if (r.get("published_at") or "")[:10] == TODAY), None)
    if rel:
        t = dt.datetime.fromisoformat(rel["published_at"].replace("Z", "+00:00")) + dt.timedelta(hours=3)
        late = t.hour * 60 + t.minute - (4 * 60)
        lines.append(f"{'✅' if late <= 30 else '⚠️'} Yayın saati: **{t:%H:%M} TR**"
                     f"{'' if late <= 30 else f' (hedef 04:00, {late} dk geç)'} · "
                     f"[{rel['tag_name']}]({rel['html_url']})")
    else:
        ok = False
        lines.append("❌ Bugün release oluşmamış.")

    today_v = [v for v in vids if v["published"][:10] == TODAY]
    if today_v:
        lines.append(f"✅ YouTube: [{today_v[0]['title']}]({today_v[0]['url']})")
    elif TODAY < YT_RESUME:
        lines.append("⏸️ YouTube: planlı ara, Make kotası 1 Ocak'ta açılıyor (ilk video 02.01).")
    else:
        ok = False
        lines.append("❌ YouTube'da bugün yeni video yok (Make 2. senaryoyu kontrol et).")
    return ok, lines


# ---------------------------------------------------------------- analysis
REVIEW_PROMPT = """You are the growth analyst of an automated English YouTube Shorts channel
(unsolved historical/archaeological mysteries, ~20-25 s, 4 scenes, AI voiceover, stock
footage). One video is published every day around 01:00 UTC. The goal is steady daily
growth in views, likes, comments and followers.

DATA (JSON): newest first. views/likes are lifetime totals now; age_h = hours since
publish; views_24h = views about one day after publishing (only when history exists);
scene1 = on-screen hook (first second), scene4 = closing question.
{data}

FACEBOOK REELS (last 30 days, newest first; plays, reach, avg_watch_s vs length_s,
reactions, follows; same videos, Facebook caption text as title). null = not connected:
{fb}

CURRENT LESSONS (already applied to the script writer):
{lessons}

IMPORTANT CONTEXT: Facebook is the channel's main platform and ranks videos very
differently from YouTube (e.g. a child-sacrifice topic got 0 YouTube views but 6,400
Facebook plays). Judge performance mainly by Facebook plays, average watch time and
follows; use YouTube as a secondary signal. If FACEBOOK REELS is null, do NOT write
lessons that avoid or prefer whole topics or themes; limit lessons to craft (hook
wording, title style, pacing, closing question).

TASK
1. Review YESTERDAY'S video (the newest one with age_h >= 18) against the channel's
   typical performance: hook, title, topic, story, closing question.
2. Look for patterns across all videos (which topics, hook styles, title styles win).
   The sample is small and noisy: only claim a pattern when the gap is large and
   repeated; otherwise say the evidence is weak. Do not chase one-off outliers.
3. Update the lessons: keep the ones still supported, drop or soften ones the data
   contradicts, add new ones only with evidence. Max 8 lessons, each one short,
   concrete, imperative English sentence the script writer can follow
   (e.g. "Open with a number of bodies or people when the story has one").
   Lessons may NOT touch factual accuracy, the JSON format, or the closing
   question format (those rules are locked).
4. Propose ONE small experiment for tomorrow's video (English, one sentence).
5. Plan the next {qlen} topics (topic_queue, in publishing order). Every topic MUST be a
   real, well-documented case from mainstream archaeological/historical sources (no
   hoaxes, no living private people, no recent crimes with identifiable victims).
   Write each one like the existing list: one short English line naming the concrete
   case and its strongest visual (e.g. "The Roopkund lake of skeletons"). NO numbers,
   counts, dates or claimed details in the topic line (the script writer adds verified
   facts later); a wrong number here would spread misinformation. Prefer cases you are
   certain exist, with a known site name.
   Do NOT repeat a topic that is already in ALREADY USED (same case in other words
   counts as a repeat, and so does the same site under another name, e.g. Kutna Hora =
   Sedlec). About 2 out of 3 should follow the winning pattern in the data;
   about 1 out of 3 should test a different kind of mystery, so the channel keeps
   learning. You may keep good entries from CURRENT QUEUE.
   VARIETY IS REQUIRED: Meta demonetizes pages that post template content. Never put two
   topics of the same kind (e.g. two frozen mummies, two submerged skeletons) within 14
   entries, and mix subjects: ships, ruins, artifacts, cities, vanished people, bodies.
   Lessons must not force the same setting, body type or sentence pattern on every video.

ALREADY USED (do not repeat):
{used}

CURRENT QUEUE:
{queue}

Respond with ONLY raw JSON:
{{"report_tr": "Turkish, for the owner, as SHORT markdown bullets (no headings, no tables): exactly 4 bullets starting with these bold labels: **Dünkü video:** ..., **Örüntü:** ..., **Değiştirdiğim:** ..., **Onayın gereken:** ... ('Yok' if nothing needs the owner). Each bullet max 2 short sentences; use concrete numbers.",
  "lessons": ["..."],
  "lessons_tr": ["the same lessons, same order, translated to short Turkish"],
  "experiment_tr": "the experiment translated to Turkish",
  "experiment": "...",
  "topic_queue": ["...", "..."]}}"""


def used_topics(vids):
    lines = [t.strip() for t in TOPICS.read_text().splitlines() if t.strip()]
    used = set(lines)  # the whole old list has run at least once (daily rotation since July)
    for v in vids:
        if v.get("topic"):
            used.add(v["topic"])
        used.add(v["title"].replace("#shorts", "").strip())
    return sorted(used)


def review(vids, fb=None):
    sys.path.insert(0, str(ROOT / "scripts"))
    from generate import gemini, parse  # noqa: E402
    keys = ("title", "published", "age_h", "views", "views_24h", "views_gain_last_day",
            "likes", "topic", "scene1", "scene2", "scene3", "scene4")
    data = [{k: v.get(k) for k in keys if v.get(k) is not None} for v in vids]
    lessons = LEARN.read_text().strip() if LEARN.exists() else "(none yet)"
    d = parse(gemini(REVIEW_PROMPT.format(data=json.dumps(data, ensure_ascii=False, indent=1),
                                          lessons=lessons, qlen=QUEUE_LEN,
                                          used="\n".join(used_topics(vids)),
                                          queue=QUEUE.read_text().strip() if QUEUE.exists()
                                          else "(empty)",
                                          fb=json.dumps(fb["reels"][:30], ensure_ascii=False)
                                          if fb else "null")))
    les = [re.sub(r"\s+", " ", str(x)).strip() for x in d.get("lessons", []) if str(x).strip()]
    les = [x[:220] for x in les][:8]
    exp = re.sub(r"\s+", " ", str(d.get("experiment", ""))).strip()[:220]
    q = [re.sub(r"\s+", " ", str(x)).strip()[:120] for x in d.get("topic_queue", [])
         if str(x).strip()]
    usedl = {u.lower() for u in used_topics(vids)}
    q = [x for x in dict.fromkeys(q) if x.lower() not in usedl][:QUEUE_LEN]
    tr = [re.sub(r"\s+", " ", str(x)).strip() for x in d.get("lessons_tr", [])]
    global LESSONS_TR  # noqa: PLW0603
    LESSONS_TR = tr[:len(les)] if len(tr) >= len(les) else []
    global EXPERIMENT_TR
    EXPERIMENT_TR = re.sub(r"\s+", " ", str(d.get("experiment_tr", ""))).strip()
    return str(d.get("report_tr", "")).strip(), les, exp, q


# ---------------------------------------------------------------- main
LESSONS_TR = []
EXPERIMENT_TR = ""


def render(ok, lines, vids, fb, money, analysis, les, exp, queue):
    d = dt.date.fromisoformat(TODAY)
    aylar = "Oca Şub Mar Nis May Haz Tem Ağu Eyl Eki Kas Ara".split()
    out = [f"# {'✅' if ok else '❌'} {d.day} {aylar[d.month - 1]} {d.year} · "
           f"{'Her şey yolunda' if ok else 'Dikkat: sorun var'}", ""]

    # --- headline numbers
    def fb_for(yt):
        """Facebook reel posted closest in time (within 3 h) to this YouTube upload."""
        try:
            t = ts(yt["published"])
        except Exception:
            return {}
        best, gap = {}, 3 * 3600
        for r in (fb or {}).get("reels", []):
            try:
                g = abs((dt.datetime.strptime(r["created"], "%Y-%m-%dT%H:%M:%S%z") - t).total_seconds())
            except Exception:
                continue
            if g < gap:
                best, gap = r, g
        return best
    last = vids[0] if vids else None
    last_fb = fb_for(last) if last else None
    if money:
        gain = f" ({money['per_day']:+.1f}/gün)" if money.get("per_day") is not None else ""
        out += ["| 👥 FB takipçi | ▶️ FB oynatma (28 gün) | 🎬 Son video FB | 📺 Son video YT |",
                "|:---:|:---:|:---:|:---:|",
                f"| **{n(money['followers'])}**{gain} | **{n(money['views28'])}** | "
                f"**{n(last_fb and last_fb['plays'])}** | **{n(last and last['views'])}** |", ""]

    # --- health
    out += ["### 🩺 Sistem durumu", "", "| | Kontrol |", "|:---:|---|"]
    for l in lines:
        icon, _, text = l.partition(" ")
        out.append(f"| {icon} | {text} |")
    out.append("")

    # --- per video, YouTube + Facebook side by side
    out += ["### 🎬 Son 7 video", "",
            "| Tarih | Video | FB ▶️ | FB ⏱️ sn | FB ➕takip | YT 👁️ | YT 👍 |",
            "|---|---|---:|---:|---:|---:|---:|"]
    for v in vids[:7]:
        day = v["published"][:10]
        r = fb_for(v)
        title = v["title"].replace("#shorts", "").strip()[:42]
        out.append(f"| {day[8:10]}.{day[5:7]} | [{title}]({v['url']}) | **{n(r.get('plays'))}** | "
                   f"{r.get('avg_watch_s') or '—'} | {n(r.get('follows'))} | {n(v['views'])} | "
                   f"{n(v['likes'])} |" if v.get("url") else
                   f"| {day[8:10]}.{day[5:7]} | {title} | **{n(r.get('plays'))}** | "
                   f"{r.get('avg_watch_s') or '—'} | {n(r.get('follows'))} | {n(v['views'])} | "
                   f"{n(v['likes'])} |")
    out.append("")

    # --- monetization
    if money:
        f, v = money["followers"], money["views28"]
        eta = (f"~{money['eta']} gün" if money.get("eta") else
               "birkaç günlük veriden sonra" if money.get("per_day") is None else
               f"bu hızla 10 yıldan fazla (günde {money['per_day']:+.1f}); takipçi dönüşümü artmalı")
        out += ["### 💰 Para kazanma yolu", "",
                "_Facebook “İçeriklerden Para Kazanma”: 6 şarttan 4'ü tamam, eksik olan 2'si:_", "",
                "| Şart | Şu an | Hedef | İlerleme |", "|---|---:|---:|---|",
                f"| Takipçi | {n(f)} | {n(GOAL_FOLLOWERS)} | {bar(f / GOAL_FOLLOWERS)} %{100 * f / GOAL_FOLLOWERS:.1f} |",
                f"| 28 günde görüntüleme | {n(v)} | {n(GOAL_VIEWS28)} | {bar(v / GOAL_VIEWS28)} %{100 * v / GOAL_VIEWS28:.1f} |",
                "", f"Bu hızla takipçi hedefi: **{eta}** · İzlenme süresi (60 gün): {n(money['watch60'])} dk", ""]

    # --- analysis
    if analysis:
        out += ["### 🧠 Analiz", "", analysis, ""]
    if les:
        out += ["### 🛠️ Yarının videosuna uygulanan dersler", ""]
        out += [f"- {x}" for x in (LESSONS_TR or les)]
        if exp:
            out += ["", f"🧪 **Deney:** {EXPERIMENT_TR or exp}"]
        out.append("")
    if queue:
        out += ["### 📅 Sıradaki konular", "", "| Gün | Saat | Konu |", "|:---:|:---:|---|"]
        for i, t in enumerate(queue):
            day = max(d + dt.timedelta(days=1), dt.date.fromisoformat(RESUME)) + dt.timedelta(days=i)
            out.append(f"| {day.day:02d}.{day.month:02d} | 04:00 | {t} |")
        out.append("")
    if not fb:
        out.append("_Facebook verisi alınamadı._")
    return "\n".join(out)


def already_reported():
    """Scheduled backups: skip if today's report was already posted."""
    if os.environ.get("GITHUB_EVENT_NAME") != "schedule":
        return False
    try:
        issues = gh("issue", "list", "-R", REPO, "--state", "open", "--search",
                    f"in:title \"{ISSUE_TITLE}\"", "--json", "number,title")
        num = next(i["number"] for i in issues if i["title"] == ISSUE_TITLE)
        last = gh("api", f"repos/{REPO}/issues/{num}/comments?per_page=100")
        return any(c["created_at"][:10] == TODAY for c in last)
    except Exception:
        return False


def main():
    if DRY and os.environ.get("FB_PAGE_TOKEN"):
        for r in facebook()["reels"][:12]:
            print("[retention]", r["published"], r["plays"], r["length_s"], r["retention"],
                  (r["title"] or "")[:50])
    if already_reported():
        print("[report] today's report already posted, skipping")
        return
    yt_err = None
    try:
        vids = youtube_rss()
    except RuntimeError as e:
        vids, yt_err = [], str(e)
    attach_scripts(vids)
    new_rows = snapshot(vids)
    ok, lines = health(vids)
    if yt_err:  # do not raise a false alarm about YouTube when only the feed is down
        lines = [l for l in lines if "YouTube" not in l] + [f"⚠️ {yt_err} (YouTube verisi bu raporda yok)"]
        ok = all(not l.startswith("❌") for l in lines)
    fb = None
    try:
        fb = facebook()
    except BaseException as e:
        lines.append(f"⚠️ Facebook verisi alınamadı: {e}")
    if fb:
        if any(r["published"] == TODAY for r in fb["reels"]):
            lines.append("✅ Facebook: bugünkü reel yayında")
        elif TODAY >= RESUME:
            ok = False
            lines.append("❌ Facebook'ta bugün yeni reel yok (GitHub `daily-short` loguna bak).")

    money = None
    if fb:
        try:
            money = monetization(fb)
        except Exception as e:
            lines.append(f"⚠️ Para kazanma takibi hesaplanamadı: {e}")
    analysis, les, exp, queue = "", [], "", []
    try:
        analysis, les, exp, queue = review(vids, fb)
    except BaseException as e:  # never lose the health report
        analysis = f"⚠️ Gemini analizi yapılamadı: {e}"

    body = render(ok, lines, vids, fb, money, analysis, les, exp, queue)
    print(body)
    if DRY:
        return

    METRICS.parent.mkdir(exist_ok=True)
    with METRICS.open("a") as f:
        for r in new_rows:
            f.write(json.dumps(r) + "\n")
    cache = json.loads(VIDEOS.read_text()) if VIDEOS.exists() else {}
    for v in vids:
        cache.setdefault(v["id"], {k: v.get(k) for k in
                                   ("title", "published", "topic", "scene1", "scene2",
                                    "scene3", "scene4") if v.get(k)})
    VIDEOS.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    if queue:
        QUEUE.write_text("\n".join(queue) + "\n")
    if les:
        LEARN.write_text("\n".join(f"- {x}" for x in les)
                         + (f"\nEXPERIMENT FOR THIS VIDEO: {exp}" if exp else "") + "\n")
    git = ["git", "-c", "user.name=tsc-daily-bot",
           "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]
    subprocess.run(["git", "add", "state", "prompts"], cwd=ROOT)
    subprocess.run(git + ["commit", "-qm", f"Daily review {TODAY}"], cwd=ROOT)
    subprocess.run(git + ["pull", "-q", "--rebase"], cwd=ROOT)
    subprocess.run(["git", "push", "-q"], cwd=ROOT)

    issues = gh("issue", "list", "-R", REPO, "--state", "open", "--search",
                f"in:title \"{ISSUE_TITLE}\"", "--json", "number,title")
    num = next((i["number"] for i in issues if i["title"] == ISSUE_TITLE), None)
    if num is None:
        url = gh("issue", "create", "-R", REPO, "--title", ISSUE_TITLE, "--body",
                 "Her sabah otomatik rapor buraya yorum olarak eklenir.", parse=False).strip()
        num = int(url.rstrip("/").split("/")[-1])
    # an @mention makes GitHub e-mail the owner even when they do not watch the repo
    owner = REPO.split("/")[0]
    gh("issue", "comment", str(num), "-R", REPO, "--body", f"@{owner}\n\n{body}", parse=False)
    if not ok:
        subprocess.run(["gh", "label", "create", "alarm", "-R", REPO, "--color", "d73a4a"],
                       capture_output=True)
        gh("issue", "edit", str(num), "-R", REPO, "--add-label", "alarm", parse=False)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
