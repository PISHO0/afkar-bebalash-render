#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pipeline.py — مصنع فيديوهات "أفكار ببلاش" (GitHub Actions، من غير n8n)

كل يوم بيعمل فيديو قصير عن أداة مجانية مختلفة، ويرفعه على يوتيوب Private.

الخطوات:
  1. يقرأ آخر أداة اتعمل عنها فيديو (last-tool.txt) عشان ميكررهاش.
  2. جيميناي (مفتاح مجاني) يختار أداة مختلفة من tools-list.md ويكتب سكربت
     باللهجة المصرية (60-90 ثانية) + كلمات بحث لفيديو الخلفية.
  3. Pixabay (مفتاح مجاني) يجيب فيديو خلفية مناسب.
  4. يبني ملف ترجمة ASS (خط Noto Naskh Arabic — عربي متصل ومن اليمين للشمال).
  5. ينزل فيديو الخلفية ويركّب MP4 مقاس 1920x1080 بالـ ffmpeg عن طريق render-script.sh.
  6. جيميناي يكتب عنوان ووصف وتاجات بالعربي.
  7. يرفع الفيديو على يوتيوب بحالة Private — لازم Private، مفيش نشر تلقائي.

الاستخدام (من جوه GitHub Actions أو يدوي):
  python3 pipeline.py
  python3 pipeline.py --dry-run     # تجربة من غير أي اتصال: بيانات عينة + تركيب حقيقي لو ffmpeg موجود
  python3 pipeline.py --force-tool "Canva free"   # يجبر أداة معينة (للتجربة اليدوية)

المفاتيح المطلوبة كمتغيرات بيئة (GitHub Secrets في الـ workflow):
  GEMINI_API_KEY, PIXABAY_API_KEY,
  YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN
ممنوع تحط أي مفتاح هنا في الملف أو في الـ repo.

لو أي خطوة فشلت، السكربت بيقف فوراً وبيطبع رسالة خطأ واضحة (fail loudly).
"""

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time

import requests

# ---------------------------------------------------------------------------
# الإعدادات
# ---------------------------------------------------------------------------

GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{GEMINI_MODEL}:generateContent"
)
PIXABAY_URL = "https://pixabay.com/api/videos/"
YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_CATEGORY_EDUCATION = "27"  # Education — أقرب تصنيف لشرح الأدوات

# قائمة احتياطية لو ملف tools-list.md مش موجود (لازم تبقى نفس القائمة في الملف)
FALLBACK_TOOLS = [
    "Google Flow", "ChatGPT free", "Gemini", "Canva free", "CapCut",
    "Leonardo AI free", "Gamma", "Notion free", "Trello free", "Google Docs",
    "Google Sheets", "Pixabay", "Pexels", "Remove.bg", "ElevenLabs free",
    "Clipchamp", "Photopea", "Figma free", "Mailchimp free", "Google Forms",
    "Calendly free", "Buffer free", "Grammarly free", "DeepL free",
    "Perplexity free", "Claude free", "Ideogram free", "Runway free",
    "HeyGen free", "Opus Clip free",
]

WORKDIR = os.path.dirname(os.path.abspath(__file__))
TOOLS_FILE = os.path.join(WORKDIR, "tools-list.md")
LAST_TOOL_FILE = os.path.join(WORKDIR, "last-tool.txt")
RENDER_SCRIPT = os.path.join(WORKDIR, "render-script.sh")
BACKGROUND_FILE = os.path.join(WORKDIR, "background.mp4")
SUBTITLES_FILE = os.path.join(WORKDIR, "subtitles.ass")
VIDEO_FILE = os.path.join(WORKDIR, "video.mp4")
METADATA_FILE = os.path.join(WORKDIR, "metadata.json")

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger("afkar-factory")


class PipelineError(Exception):
    """خطأ في أي خطوة — يوقف المصنع كله برسالة واضحة."""


# ---------------------------------------------------------------------------
# 1) قائمة الأدوات + آخر أداة
# ---------------------------------------------------------------------------

def load_tools():
    """يقرأ أسماء الأدوات الـ 30 من tools-list.md (سطور مرقمة)."""
    if os.path.exists(TOOLS_FILE):
        tools = []
        with open(TOOLS_FILE, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"^\d+\.\s+\*\*(.+?)\*\*", line.strip())
                if m:
                    tools.append(m.group(1).strip())
        if len(tools) >= 10:
            log.info("Loaded %d tools from tools-list.md", len(tools))
            return tools
        log.warning("tools-list.md has only %d tools, using fallback list",
                    len(tools))
    log.info("Using built-in fallback tool list (%d tools)", len(FALLBACK_TOOLS))
    return list(FALLBACK_TOOLS)


def read_last_tool():
    if os.path.exists(LAST_TOOL_FILE):
        with open(LAST_TOOL_FILE, encoding="utf-8") as f:
            return f.read().strip() or "none"
    return "none"


def write_last_tool(tool_name):
    with open(LAST_TOOL_FILE, "w", encoding="utf-8") as f:
        f.write(tool_name + "\n")
    log.info("last-tool.txt updated: %s", tool_name)


# ---------------------------------------------------------------------------
# 2) جيميناي — اختيار الأداة + السكربت
# ---------------------------------------------------------------------------

def gemini_generate(api_key, prompt, temperature, max_tokens, retries=3):
    """ينادي Gemini API ويرجع النص. يعيد المحاولة 3 مرات لو فشل مؤقتاً."""
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    body = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "maxOutputTokens": max_tokens,
        },
    }
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(GEMINI_URL, headers=headers,
                                 json=body, timeout=60)
            if resp.status_code == 429:
                wait = 20 * attempt
                log.warning("Gemini rate-limited (429), waiting %ds", wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return text.strip()
        except (requests.RequestException, KeyError, IndexError) as e:
            last_err = e
            log.warning("Gemini attempt %d/%d failed: %s", attempt, retries, e)
            time.sleep(5 * attempt)
    raise PipelineError(f"Gemini API failed after {retries} attempts: {last_err}")


def parse_gemini_json(text, required_fields):
    """يفك رد جيميناي كـ JSON (بيشيل ```json لو موجود) ويتأكد من الحقول."""
    cleaned = re.sub(r"```json", "", text, flags=re.IGNORECASE)
    cleaned = cleaned.replace("```", "").strip()
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError as e:
        raise PipelineError(
            f"Gemini did not return valid JSON: {e}. Raw reply (first 300 chars): "
            f"{text[:300]}"
        )
    missing = [f for f in required_fields if not data.get(f)]
    if missing:
        raise PipelineError(
            f"Gemini JSON missing required fields {missing}. Reply: {text[:300]}"
        )
    return data


def pick_tool_and_script(api_key, tools, last_tool, force_tool=None):
    """جيميناي يختار أداة مختلفة عن البارح ويكتب السكربت باللهجة المصرية."""
    if force_tool:
        if force_tool not in tools:
            raise PipelineError(
                f"Forced tool '{force_tool}' is not in the 30-tool list.")
        if force_tool == last_tool:
            raise PipelineError(
                f"Forced tool '{force_tool}' is yesterday's tool — pick another.")
        tool_list = ", ".join(tools)
        prompt = (
            "أنت كاتب سكربتات لقناة يوتيوب عربية اسمها (أفكار ببلاش) عن أدوات "
            "ومواقع مجانية، باللهجة المصرية، من غير ظهور أي شخص. اكتب سكربت "
            f"فيديو قصير عن الأداة دي بالظبط: {force_tool}. السكربت (60-90 ثانية "
            "عند القراءة، حوالي 130-160 كلمة) باللهجة المصرية: يبدأ بخطاف قوي "
            "في أول 5 ثواني، يشرح الأداة بتعمل إيه، وإزاي تكسب منها فلوس، "
            "وينتهي بدعوة للاشتراك. رد بـ JSON فقط، من غير أي نص زيادة، بهذا "
            "الشكل بالظبط: {\"tool_name\": \"...\", \"tool_url\": \"...\", "
            "\"script_eg\": \"...\", \"search_keywords\": \"كلمات بحث إنجليزية "
            "قصيرة لفيديو خلفية مناسب للأداة\"}"
        )
    else:
        tool_list = ", ".join(tools)
        prompt = (
            "أنت كاتب سكربتات لقناة يوتيوب عربية اسمها (أفكار ببلاش) عن أدوات "
            "ومواقع مجانية، باللهجة المصرية، من غير ظهور أي شخص. اختر أداة "
            "واحدة مختلفة من القائمة دي، وممنوع تختار الأداة دي: "
            f"{last_tool}. القائمة: {tool_list}. اكتب سكربت فيديو قصير "
            "(60-90 ثانية عند القراءة، حوالي 130-160 كلمة) باللهجة المصرية: "
            "يبدأ بخطاف قوي في أول 5 ثواني، يشرح الأداة بتعمل إيه، وإزاي "
            "تكسب منها فلوس، وينتهي بدعوة للاشتراك. رد بـ JSON فقط، من غير "
            "أي نص زيادة، بهذا الشكل بالظبط: {\"tool_name\": \"...\", "
            "\"tool_url\": \"...\", \"script_eg\": \"...\", "
            "\"search_keywords\": \"كلمات بحث إنجليزية قصيرة لفيديو خلفية "
            "مناسب للأداة\"}"
        )

    # 3 محاولات: لو جيميناي اختار أداة برّه القائمة أو كرر أداة البارح
    # أو رجّع JSON مكسور، نعيد.
    for attempt in range(1, 4):
        text = gemini_generate(api_key, prompt, temperature=0.9,
                               max_tokens=4000)
        try:
            data = parse_gemini_json(
                text, ["tool_name", "script_eg", "search_keywords"])
        except PipelineError as e:
            log.warning("Gemini reply was not valid JSON (%s), retrying...", e)
            continue
        tool = data["tool_name"].strip()
        if tool == last_tool:
            log.warning("Gemini picked yesterday's tool (%s), retrying...", tool)
            continue
        if tool not in tools:
            log.warning("Gemini picked '%s' (not in the 30-tool list), "
                        "retrying...", tool)
            continue
        words = len(data["script_eg"].split())
        log.info("Tool picked: %s (script %d words)", tool, words)
        if not 100 <= words <= 200:
            log.warning("Script is %d words (target 130-160) — using it anyway",
                        words)
        return data
    raise PipelineError(
        "Gemini kept picking an invalid or repeated tool after 3 attempts.")


def write_metadata(api_key, tool_name, tool_url, script_eg):
    """جيميناي يكتب عنوان ووصف وتاجات بالعربي للنشر على يوتيوب."""
    prompt = (
        "اكتب بيانات نشر يوتيوب بالعربي لفيديو قصير عن أداة مجانية اسمها: "
        f"{tool_name}. السكربت: {script_eg}. رد بـ JSON فقط من غير أي نص "
        "زيادة، بهذا الشكل: {\"title\": \"عنوان جذاب بالعربي فيه اسم الأداة "
        "وكلمة مجاني (أقل من 70 حرف)\", \"description\": \"وصف من 3-4 سطور "
        f"بالعربي يشرح الأداة ويحط رابطها {tool_url} ويدعو للاشتراك في قناة "
        "أفكار ببلاش\", \"tags\": [\"تاجات عربية قصيرة\", \"بالعربي\"]}"
    )
    text = gemini_generate(api_key, prompt, temperature=0.7, max_tokens=1000)
    meta = parse_gemini_json(text, ["title", "description", "tags"])
    if len(meta["title"]) > 100:
        log.warning("Title is %d chars (YouTube limit is 100) — truncating",
                    len(meta["title"]))
        meta["title"] = meta["title"][:97] + "..."
    log.info("Title: %s", meta["title"])
    return meta


# ---------------------------------------------------------------------------
# 3) Pixabay — فيديو الخلفية
# ---------------------------------------------------------------------------

def fetch_background_video(api_key, keywords, tool_name):
    """يجيب فيديو خلفية من Pixabay — يفضل نسخة 1920x1080 لو موجودة."""
    params = {
        "key": api_key,
        "q": keywords,
        "per_page": 3,
        "video_type": "film",
        "safesearch": "true",
    }
    resp = requests.get(PIXABAY_URL, params=params, timeout=30)
    resp.raise_for_status()
    hits = resp.json().get("hits", [])
    if not hits:
        # محاولة تانية بكلمات أبسط (اسم الأداة بس)
        log.warning("Pixabay: no results for '%s', retrying with tool name",
                    keywords)
        params["q"] = tool_name
        resp = requests.get(PIXABAY_URL, params=params, timeout=30)
        resp.raise_for_status()
        hits = resp.json().get("hits", [])
    if not hits:
        raise PipelineError(
            f"Pixabay returned no videos for '{keywords}' nor '{tool_name}'.")
    videos = hits[0].get("videos", {})
    chosen = videos.get("large") or videos.get("medium") or \
        videos.get("small") or videos.get("tiny")
    if not chosen:
        raise PipelineError("Pixabay hit has no downloadable video variant.")
    log.info("Background video: %dx%d (%s)",
             chosen.get("width"), chosen.get("height"), chosen["url"][:80])
    return chosen["url"]


def download_file(url, dest, timeout=120):
    log.info("Downloading %s ...", url[:100])
    with requests.get(url, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                if chunk:
                    f.write(chunk)
    size = os.path.getsize(dest)
    if size < 10_000:
        raise PipelineError(f"Downloaded file too small ({size} bytes): {url}")
    log.info("Downloaded %s (%d bytes)", dest, size)


# ---------------------------------------------------------------------------
# 4) الترجمة ASS — نفس تنسيق نسخة n8n (خط Noto Naskh Arabic)
# ---------------------------------------------------------------------------

def ass_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_subtitles(tool_name, script_eg):
    """يبني ملف ASS: سطر عنوان أول 3 ثواني، وبعدين السكربت متقسم أسطر
    قصيرة (حوالي 8 كلمات للسطر)، كل سطر حسب عدد كلماته (2.5 كلمة/ثانية).
    بيرجع (نص ملف ASS، المدة الكلية بالثواني)."""
    words = script_eg.split()
    lines = [" ".join(words[i:i + 8]) for i in range(0, len(words), 8)]
    t = 3.0
    events = [f"Dialogue: 0,{ass_time(0)},{ass_time(3)},Title,,0,0,0,,{tool_name}"]
    for line in lines:
        dur = max(2.0, len(line.split()) / 2.5)
        events.append(
            f"Dialogue: 0,{ass_time(t)},{ass_time(t + dur)},Default,,0,0,0,,{line}")
        t += dur
    total_duration = int(t + 1)
    ass = (
        "[Script Info]\n"
        f"Title: {tool_name}\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n"
        "\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
        "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,Noto Naskh Arabic,48,&H00FFFFFF,&H000000FF,"
        "&H00000000,&H80000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,70,1\n"
        "Style: Title,Noto Naskh Arabic,54,&H0000C8FF,&H000000FF,"
        "&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,0,8,10,10,120,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text\n"
        + "\n".join(events)
        + "\n"
    )
    log.info("Subtitles built: %d lines, video duration ~%ds",
             len(lines), total_duration)
    return ass, total_duration


# ---------------------------------------------------------------------------
# 5) التركيب بالـ ffmpeg
# ---------------------------------------------------------------------------

def render_video(duration):
    """يشغّل render-script.sh (نفس سكربت نسخة n8n) ويركّب الفيديو النهائي."""
    if not os.path.exists(RENDER_SCRIPT):
        raise PipelineError(f"Render script not found: {RENDER_SCRIPT}")
    if not os.path.exists(BACKGROUND_FILE):
        raise PipelineError(f"Background video not found: {BACKGROUND_FILE}")
    if not os.path.exists(SUBTITLES_FILE):
        raise PipelineError(f"Subtitles file not found: {SUBTITLES_FILE}")
    log.info("Rendering video.mp4 (%ds) ...", duration)
    result = subprocess.run(
        ["bash", RENDER_SCRIPT, BACKGROUND_FILE, SUBTITLES_FILE,
         VIDEO_FILE, str(duration)],
        cwd=WORKDIR, capture_output=True, text=True, timeout=900,
    )
    if result.returncode != 0:
        raise PipelineError(
            "ffmpeg render failed:\n" + (result.stderr or result.stdout)[-2000:])
    if not os.path.exists(VIDEO_FILE) or os.path.getsize(VIDEO_FILE) < 100_000:
        raise PipelineError("Render finished but video.mp4 is missing or tiny.")
    log.info("Rendered %s (%d bytes)", VIDEO_FILE, os.path.getsize(VIDEO_FILE))


# ---------------------------------------------------------------------------
# 6) الرفع على يوتيوب — Private بس
# ---------------------------------------------------------------------------

def upload_to_youtube(title, description, tags):
    """يرفع video.mp4 على يوتيوب بحالة private، باستخدام الـ refresh token.
    الـ import بتاع googleapiclient جوه الدالة عشان الـ dry-run ميحتاجهوش."""
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    client_id = os.environ.get("YOUTUBE_CLIENT_ID")
    client_secret = os.environ.get("YOUTUBE_CLIENT_SECRET")
    refresh_token = os.environ.get("YOUTUBE_REFRESH_TOKEN")
    if not all([client_id, client_secret, refresh_token]):
        raise PipelineError(
            "Missing YouTube OAuth secrets: set YOUTUBE_CLIENT_ID, "
            "YOUTUBE_CLIENT_SECRET and YOUTUBE_REFRESH_TOKEN.")
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=[YOUTUBE_UPLOAD_SCOPE],
    )
    youtube = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": YOUTUBE_CATEGORY_EDUCATION,
        },
        "status": {
            # لازم Private — مفيش نشر تلقائي أبداً. بيشوي يراجع وينشر بنفسه.
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(VIDEO_FILE, mimetype="video/mp4", resumable=True)
    log.info("Uploading to YouTube as PRIVATE: %s", title)
    request = youtube.videos().insert(
        part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            log.info("Upload progress: %d%%", int(status.progress() * 100))
    video_id = response["id"]
    actual_privacy = response["status"]["privacyStatus"]
    if actual_privacy != "private":
        raise PipelineError(
            f"SAFETY STOP: YouTube returned privacyStatus="
            f"'{actual_privacy}', expected 'private'. Video ID: {video_id}")
    log.info("Uploaded PRIVATE: https://www.youtube.com/watch?v=%s", video_id)
    return video_id


# ---------------------------------------------------------------------------
# التشغيل الرئيسي
# ---------------------------------------------------------------------------

DRY_RUN_SAMPLE = {
    "tool_name": "Google Flow",
    "tool_url": "https://flow.google/",
    "script_eg": (
        "خمس أدوات ذكاء اصطناعي مجانية مية في المية، تعمل بيها فلوس من غير "
        "ما تدفع جنيه واحد. أول أداة معانا النهاردة هي جوجل فلو، ودي أداة "
        "من جوجل بتعمل فيديوهات بالذكاء الاصطناعي، وكل يوم ليك خمسين رصيد "
        "مجاني تقدر تعمل بيهم فيديوهات وتجرب أفكارك. كل اللي عليك إنك تكتب "
        "وصف الفيديو اللي في دماغك، وهي تطلعهولك جاهز في ثواني. ولو عجبك "
        "الفيديو ده، اعمل اشتراك في القناة عشان تشوف باقي الأدوات."
    ),
    "search_keywords": "futuristic technology workspace",
}


def main():
    parser = argparse.ArgumentParser(description="Afkar Bebalash daily video factory")
    parser.add_argument("--dry-run", action="store_true",
                        help="تجربة من غير أي اتصال: بيانات عينة، وتركيب حقيقي لو ffmpeg موجود")
    parser.add_argument("--force-tool", default=None,
                        help="يجبر أداة معينة من القائمة (للتجربة اليدوية)")
    parser.add_argument("--skip-upload", action="store_true",
                        help="يركّب الفيديو بس من غير ما يرفعه على يوتيوب")
    args = parser.parse_args()

    tools = load_tools()
    last_tool = read_last_tool()
    log.info("Last tool was: %s", last_tool)

    gemini_key = os.environ.get("GEMINI_API_KEY")
    pixabay_key = os.environ.get("PIXABAY_API_KEY")

    if args.dry_run:
        log.info("DRY RUN — no API calls, sample data only")
        picked = dict(DRY_RUN_SAMPLE)
        if picked["tool_name"] == last_tool:
            picked["tool_name"] = "ChatGPT free"  # عشان التجربة متكررش البارح
        meta = {
            "title": "جوجل فلو مجاني 100% — اعمل فيديوهات بالذكاء الاصطناعي ببلاش",
            "description": "شرح أداة Google Flow المجانية من قناة أفكار ببلاش.",
            "tags": ["أدوات مجانية", "ذكاء اصطناعي", "جوجل فلو"],
        }
        background_url = None
    else:
        if not gemini_key:
            raise PipelineError("Missing secret GEMINI_API_KEY.")
        if not pixabay_key:
            raise PipelineError("Missing secret PIXABAY_API_KEY.")
        picked = pick_tool_and_script(gemini_key, tools, last_tool,
                                      force_tool=args.force_tool)
        background_url = fetch_background_video(
            pixabay_key, picked["search_keywords"], picked["tool_name"])
        meta = write_metadata(gemini_key, picked["tool_name"],
                              picked.get("tool_url", ""), picked["script_eg"])

    # الترجمة + التركيب
    ass_text, duration = build_subtitles(picked["tool_name"], picked["script_eg"])
    with open(SUBTITLES_FILE, "w", encoding="utf-8") as f:
        f.write(ass_text)

    if args.dry_run:
        # خلفية تجريبية مولّدة محلياً (مفيش إنترنت مطلوب)
        log.info("Dry run: generating a local test background with ffmpeg")
        result = subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i",
             "color=c=0x0a1628:s=1920x1080:d=5",
             "-vf", "format=yuv420p", "-t", "5", BACKGROUND_FILE],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode != 0:
            raise PipelineError("ffmpeg test background failed: "
                                + result.stderr[-500:])
    else:
        download_file(background_url, BACKGROUND_FILE)

    render_video(duration)

    # الرفع (يتخطى في الـ dry-run أو مع --skip-upload)
    video_id = None
    if not args.dry_run and not args.skip_upload:
        video_id = upload_to_youtube(meta["title"], meta["description"],
                                     meta["tags"])
    else:
        log.info("Upload skipped (dry-run / --skip-upload)")

    # حفظ الحالة: آخر أداة + الميتاداتا (الـ workflow بيعمل commit لـ last-tool.txt)
    write_last_tool(picked["tool_name"])
    metadata = {
        "tool_name": picked["tool_name"],
        "tool_url": picked.get("tool_url", ""),
        "title": meta["title"],
        "description": meta["description"],
        "tags": meta["tags"],
        "duration_seconds": duration,
        "video_file": "video.mp4",
        "youtube_video_id": video_id,
        "youtube_url": (f"https://www.youtube.com/watch?v={video_id}"
                        if video_id else None),
        "privacy": "private",
    }
    with open(METADATA_FILE, "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)
    log.info("Done. Tool: %s | Title: %s | YouTube: %s",
             picked["tool_name"], meta["title"], metadata["youtube_url"])
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PipelineError as e:
        log.error("PIPELINE FAILED: %s", e)
        sys.exit(1)
    except Exception as e:  # أي خطأ غير متوقع — يوقف المصنع برضه
        log.exception("PIPELINE FAILED with unexpected error: %s", e)
        sys.exit(1)
