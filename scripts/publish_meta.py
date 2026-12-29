#!/usr/bin/env python3
"""
Publish a finished video straight to Facebook Reels and Instagram Reels (no Make).

  publish_meta.py check             verify token, permissions and accounts; posts nothing
  publish_meta.py live VIDEO_URL    publish using job.json (caption) + payload.json (hashtags)

Facebook gets out.mp4 uploaded directly; Instagram fetches VIDEO_URL, which must be
public (GitHub release asset). The two platforms are independent:
one failing does not stop the other, but the script exits 1 so the run turns red.
Never retries a publish call: a lost answer could otherwise mean a double post.

Env: FB_PAGE_ID, FB_PAGE_TOKEN (pages_manage_posts, instagram_basic,
     instagram_content_publish)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VER = os.environ.get("FB_GRAPH_VERSION", "v23.0")
PAGE = os.environ.get("FB_PAGE_ID", "").strip()
TOKEN = os.environ.get("FB_PAGE_TOKEN", "").strip()


def call(req):
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code} {e.read().decode(errors='replace')[:400]}")


def graph(path, method="GET", **params):
    params["access_token"] = TOKEN
    q = urllib.parse.urlencode(params)
    url = f"https://graph.facebook.com/{VER}/{path}"
    if method == "GET":
        return call(urllib.request.Request(f"{url}?{q}"))
    return call(urllib.request.Request(url, data=q.encode(), method=method))


def instagram_id():
    ig = graph(PAGE, fields="instagram_business_account{id,username}").get(
        "instagram_business_account")
    if not ig:
        raise RuntimeError("no Instagram business account linked to the Page")
    return ig


def wait(what, probe, minutes=10):
    """probe() returns True when done, False to keep waiting, raises on failure."""
    end = time.time() + minutes * 60
    while time.time() < end:
        if probe():
            return
        time.sleep(10)
    raise RuntimeError(f"{what}: still processing after {minutes} min")


def facebook(_video_url, caption):
    s = graph(f"{PAGE}/video_reels", "POST", upload_phase="start")
    vid = s["video_id"]
    data = Path("out.mp4").read_bytes()
    call(urllib.request.Request(s["upload_url"], data=data, method="POST", headers={
        "Authorization": f"OAuth {TOKEN}", "offset": "0", "file_size": str(len(data)),
        "Content-Type": "application/octet-stream"}))
    graph(f"{PAGE}/video_reels", "POST", upload_phase="finish", video_id=vid,
          video_state="PUBLISHED", description=caption)

    def done():
        st = graph(vid, fields="status").get("status", {})
        if st.get("video_status") == "error":
            raise RuntimeError(f"processing failed: {json.dumps(st)[:300]}")
        return st.get("publishing_phase", {}).get("status") == "complete"
    wait("Facebook", done)
    return vid


def instagram(video_url, caption):
    ig = instagram_id()["id"]
    c = graph(f"{ig}/media", "POST", media_type="REELS", video_url=video_url,
              caption=caption[:2200], share_to_feed="true")["id"]

    def ready():
        st = graph(c, fields="status_code,status")
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"processing failed: {st.get('status')}")
        return st.get("status_code") == "FINISHED"
    wait("Instagram", ready)
    return graph(f"{ig}/media_publish", "POST", creation_id=c)["id"]


def check():
    ok = True

    def step(name, fn):
        nonlocal ok
        try:
            print(f"OK   {name}: {fn()}")
        except Exception as e:
            ok = False
            print(f"FAIL {name}: {e}")

    def token():
        d = graph("debug_token", input_token=TOKEN)["data"]
        return {"type": d.get("type"), "expires": d.get("expires_at") or "never",
                "scopes": d.get("scopes")}
    step("page", lambda: graph(PAGE, fields="name")["name"])
    step("token", token)
    # opens an upload session only; nothing is created on the Page without "finish"
    step("facebook upload permission",
         lambda: bool(graph(f"{PAGE}/video_reels", "POST", upload_phase="start")["video_id"]))
    step("instagram account", lambda: instagram_id()["username"])
    step("instagram publish permission",
         lambda: graph(f"{instagram_id()['id']}/content_publishing_limit",
                       fields="quota_usage,config")["data"])
    return ok


def main():
    if not (PAGE and TOKEN):
        raise SystemExit("[meta] FB_PAGE_ID / FB_PAGE_TOKEN missing")
    mode = sys.argv[1] if len(sys.argv) > 1 else "check"
    if mode == "check":
        raise SystemExit(0 if check() else 1)
    if mode != "live" or len(sys.argv) < 3:
        raise SystemExit(__doc__)
    url = sys.argv[2]
    caption = json.loads(Path("job.json").read_text()).get("caption", "")
    tags = json.loads(Path("payload.json").read_text()).get("hashtags", "")
    failed = False
    for name, fn, text in (("Facebook", facebook, caption),
                           ("Instagram", instagram, f"{caption}\n\n{tags}".strip())):
        try:
            print(f"[meta] {name} published: {fn(url, text)}")
        except Exception as e:
            failed = True
            print(f"::error::{name} publish failed: {e}")
    raise SystemExit(1 if failed else 0)


if __name__ == "__main__":
    main()
