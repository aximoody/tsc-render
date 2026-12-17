#!/usr/bin/env python3
"""
Turn the repository_dispatch client_payload (from Make) into a job.json.

Make sends, in client_payload:
{
  "title": "The Roman Dodecahedron",
  "caption": "...instagram caption...",       # passed through to the callback
  "hashtags": "#history #mystery ...",         # passed through to the callback
  "question": "What do you think happened to the crew?",  # optional closing CTA
  "scenes": [
    {"text": "...", "clip": "https://.../pexels.mp4", "duration": 12},
    ...
  ]
}

Music is chosen at random from ./music/*.mp3 (committed royalty-free tracks).
Durations here are provisional; if ElevenLabs runs, tts.py overwrites them to
match the narration length.
"""
import json
import os
import random
import re
from pathlib import Path


def clean_text(t):
    """Remove stray model cue tags like [music] and backslashes from scene text."""
    if not t:
        return t
    t = re.sub(r"\[[^\]]*\]", " ", str(t))
    t = t.replace("\\", " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


payload = json.loads(os.environ.get("PAYLOAD", "{}"))

scenes = payload.get("scenes", [])
if not scenes:
    raise SystemExit("[build_job] payload has no scenes")

# fallback duration if Make didn't send one
for sc in scenes:
    sc.setdefault("duration", 12)
    sc["text"] = clean_text(sc.get("text", ""))

# --- closing question ------------------------------------------------------
# The Gemini prompt makes scene4 an open-ended question ending with
# "Tell me in the comments." That last scene is flagged as the CTA, so
# render.py shows it centered/boxed and tts.py holds it on screen a moment.
# If Make ever sends a separate "question" field instead, it is added as its
# own closing scene. In the caption, the question and the follow line are
# moved onto their own lines at the very end (Gemini must return one line).
FOLLOW_LINE = "Follow for a new unsolved mystery every day."
OLD_SUBSCRIBE_LINE = "Subscribe for a new unsolved mystery every day."  # pre-Dec-2026 prompt
CTA_SECONDS = 4  # provisional; tts.py replaces it with the real speech length

question = clean_text(payload.get("question", ""))
last = scenes[-1]
if question:
    if last["text"].lower().endswith(question.lower()):
        last["text"] = last["text"][: -len(question)].rstrip()
    if last["text"]:
        scenes.append({"text": question, "clip": last.get("clip"),
                       "duration": CTA_SECONDS, "cta": True})
    else:
        last["text"], last["cta"] = question, True
elif "?" in last["text"]:
    question = last["text"]
    last["cta"] = True


def tidy_caption(caption, question):
    """End the caption with: question, newline, follow line (each once)."""
    caption = caption or ""
    for piece in (question, FOLLOW_LINE, OLD_SUBSCRIBE_LINE if question else ""):
        if piece:
            caption = re.sub(r"\s*" + re.escape(piece), " ", caption, flags=re.I)
    caption = re.sub(r"[ \t]+", " ", caption).strip()
    if question:
        caption = f"{caption}\n\n{question}\n{FOLLOW_LINE}".strip()
    return caption


caption = tidy_caption(payload.get("caption"), question)

music_dir = Path("music")
tracks = sorted(music_dir.glob("*.mp3")) if music_dir.exists() else []
music = str(random.choice(tracks)) if tracks else None

job = {
    "title": payload.get("title", "Untitled"),
    "font": payload.get("font", "DejaVu Serif"),
    "scenes": scenes,
    "music": music,
    "caption": caption,
    "question": question,
}
Path("job.json").write_text(json.dumps(job, indent=2))
print(f"[build_job] {len(scenes)} scenes, music={music}, question={'yes' if question else 'no'}")
