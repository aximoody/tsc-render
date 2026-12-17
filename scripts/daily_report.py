#!/usr/bin/env python3
"""
Daily health report (runs after daily-short). Free: GitHub API + public YouTube RSS.

Checks today's pipeline end to end and posts a Turkish report as a comment on
the "Günlük rapor" issue (GitHub emails the repo owner). Problems are flagged
with ❌ and the issue gets the "alarm" label.

Env: GH_TOKEN, GITHUB_REPOSITORY, YT_CHANNEL_ID
"""

import datetime as dt
import json
import os
import re
import subprocess
import urllib.request
import xml.etree.ElementTree as ET

REPO = os.environ["GITHUB_REPOSITORY"]
CHANNEL = os.environ.get("YT_CHANNEL_ID", "UC0WcqjpqDsea0NlWDqfsuxg")
TODAY = dt.datetime.now(dt.timezone.utc).date()
ISSUE_TITLE = "Günlük rapor"


def gh(*args, parse=True):
    out = subprocess.run(["gh", *args], capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(out.stderr.strip())
    return json.loads(out.stdout) if parse else out.stdout


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower().replace("#shorts", ""))


def main():
    ok, lines = True, []

    # 1) daily-short run
    runs = gh("api", f"repos/{REPO}/actions/workflows/daily.yml/runs?per_page=5&event=schedule")
    run = next((r for r in runs.get("workflow_runs", [])
                if r["created_at"][:10] == TODAY.isoformat()), None)
    if not run:
        ok = False
        lines.append("❌ Bugün zamanlanmış `daily-short` çalışması yok.")
    elif run["conclusion"] != "success":
        ok = False
        lines.append(f"❌ `daily-short` başarısız: {run['conclusion']} ([log]({run['html_url']}))")
    else:
        lines.append(f"✅ `daily-short` başarılı ([log]({run['html_url']}))")

    # 2) release
    rels = gh("api", f"repos/{REPO}/releases?per_page=5")
    rel = next((r for r in rels if (r.get("published_at") or "")[:10] == TODAY.isoformat()), None)
    title = ""
    if rel:
        m = re.search(r"Automated render for: (.*)", rel.get("body") or "")
        title = m.group(1).strip() if m else ""
        lines.append(f"✅ Release: [{rel['tag_name']}]({rel['html_url']}) — {title}")
    else:
        ok = False
        lines.append("❌ Bugün release oluşmamış.")

    # 3) YouTube (public RSS: upload + views of last videos)
    try:
        with urllib.request.urlopen(
                f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL}", timeout=30) as r:
            root = ET.fromstring(r.read())
        ns = {"a": "http://www.w3.org/2005/Atom", "m": "http://search.yahoo.com/mrss/",
              "yt": "http://www.youtube.com/xml/schemas/2015"}
        vids = []
        for e in root.findall("a:entry", ns):
            st = e.find("m:group/m:community/m:statistics", ns)
            rt = e.find("m:group/m:community/m:starRating", ns)
            vids.append({
                "title": e.findtext("a:title", "", ns),
                "published": e.findtext("a:published", "", ns),
                "url": e.find("a:link", ns).get("href"),
                "views": int(st.get("views", 0)) if st is not None else 0,
                "likes": int(rt.get("count", 0)) if rt is not None else 0,
            })
        today_v = [v for v in vids if v["published"][:10] == TODAY.isoformat()]
        if today_v:
            v = today_v[0]
            match = (not title) or norm(title)[:20] == norm(v["title"])[:20]
            lines.append(f"{'✅' if match else '⚠️'} YouTube'a yüklendi: [{v['title']}]({v['url']})"
                         + ("" if match else " (başlık release ile eşleşmiyor)"))
        else:
            ok = False
            lines.append("❌ YouTube'da bugün yeni video yok (Make 2. senaryoyu kontrol et).")

        recent = vids[:7]
        if recent:
            lines.append("\n**Son videolar (izlenme / beğeni):**")
            for v in recent:
                lines.append(f"- {v['published'][:10]} · {v['views']} / {v['likes']} · {v['title']}")
            prev = [v["views"] for v in vids[1:8]]
            if prev:
                lines.append(f"\n7 günlük ortalama izlenme (bugün hariç): {sum(prev) // len(prev)}")
    except Exception as e:
        lines.append(f"⚠️ YouTube RSS okunamadı: {e}")

    lines.append("\nInstagram/Facebook: token girilmediği için otomatik doğrulanamıyor "
                 "(docs/WEEKLY_SETUP.md).")

    head = f"## {TODAY.isoformat()} — {'✅ Her şey yolunda' if ok else '❌ Sorun var'}\n\n"
    body = head + "\n".join(lines)
    print(body)
    if os.environ.get("REPORT_DRY"):
        return

    issues = gh("issue", "list", "-R", REPO, "--state", "open", "--search",
                f"in:title \"{ISSUE_TITLE}\"", "--json", "number,title")
    num = next((i["number"] for i in issues if i["title"] == ISSUE_TITLE), None)
    if num is None:
        url = gh("issue", "create", "-R", REPO, "--title", ISSUE_TITLE, "--body",
                 "Her sabah otomatik rapor buraya yorum olarak eklenir.", parse=False).strip()
        num = int(url.rstrip("/").split("/")[-1])
    gh("issue", "comment", str(num), "-R", REPO, "--body", body, parse=False)
    if not ok:
        subprocess.run(["gh", "label", "create", "alarm", "-R", REPO, "--color", "d73a4a"],
                       capture_output=True)
        gh("issue", "edit", str(num), "-R", REPO, "--add-label", "alarm", parse=False)
        raise SystemExit(1)  # failed run -> GitHub also emails the failure


if __name__ == "__main__":
    main()
