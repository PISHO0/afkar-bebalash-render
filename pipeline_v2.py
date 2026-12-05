#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pipeline_v2.py — مصنع فيديوهات "أفكار ببلاش" النسخة الطويلة (v2)

فيديو طويل 8-12 دقيقة عن أداة مجانية مختلفة كل يوم، بصوت حقيقي وانتقالات
انسيابية وكتابة متظبطة على الصوت، ويرفعه على يوتيوب Private.

الفرق عن v1 (الفيديو القصير الصامت):
  - سكربت طويل منظم (1200-1500 كلمة، 5 أقسام) بدل 100-200 كلمة.
  - تعليق صوتي حقيقي بـ Gemini TTS (صوت قابل للتغيير من TTS_VOICE)،
    فقرة فقرة، والكتابة متظبطة على مدة الصوت الفعلية.
  - مقاطع خلفية كتير من Pixabay مع انتقالات xfade انسيابية (كل ~40 ثانية
    مقطع جديد) بدل خلفية واحدة بتتكرر.
  - عنوان القسم بيظهر على الشاشة في بداية كل قسم.

الخطوات:
  1. جيميناي يختار أداة مختلفة عن البارح ويكتب سكربت طويل منظم (JSON)،
     ومعاه رابط الموقع الرسمي للأداة (tool_url).
  2. Gemini TTS يحوّل كل قسم لصوت (MP3) ويقيس مدته الفعلية.
  3. Pixabay يجيب مقاطع خلفية مناسبة لكل قسم.
  4. لقطات شاشة حقيقية من موقع الأداة نفسه (Chrome headless) بتتحول
     لمقاطع زوم بطيء وتتداخل مع مقاطع Pixabay في أول قسمين — ولو فشلت
     لأي سبب (مفيش Chrome، الموقع مردّش) الفيديو بيكمل بـ Pixabay بس.
  5. يبني ملف ترجمة ASS (عنوان الأداة + عنوان كل قسم + كلام السكربت)
     بمواقيت مبنية على مدة الصوت الفعلية.
  6. ffmpeg يركّب الفيديو: xfade بين المقاطع + الترجمة + الصوت.
  7. جيميناي يكتب عنوان ووصف وتاجات، والرفع على يوتيوب Private بس.

المفاتيح المطلوبة كمتغيرات بيئة (GitHub Secrets):
  GEMINI_API_KEY, PIXABAY_API_KEY,
  YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN
ممنوع تحط أي مفتاح هنا في الملف أو في الـ repo.
لو أي خطوة فشلت، السكربت بيقف فوراً (مفيش فيديو صامت أبداً).
"""

import argparse
import base64
import json
import logging
import os
import re
import shutil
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
TTS_MODEL = "gemini-2.5-flash-preview-tts"
TTS_URL = (
    f"https://generativelanguage.googleapis.com/v1beta/models/"
    f"{TTS_MODEL}:generateContent"
)
TTS_VOICE = "charon"  # صوت التعليق — يتغير من هنا بس (بحروف صغيرة زي ما جوجل بتكتبه)
PIXABAY_URL = "https://pixabay.com/api/videos/"
YOUTUBE_UPLOAD_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_CATEGORY_EDUCATION = "27"

# السكربت الطويل: الهدف 1200-1400 كلمة (8-12 دقيقة عند القراءة)
TARGET_WORDS_MIN = 900
TARGET_WORDS_MAX = 1500
XFADE_SECONDS = 1.0       # مدة الانتقال الانسيابي بين مقطعين
CLIP_TARGET_SECONDS = 40  # مقطع خلفية جديد كل ~40 ثانية

# لقطات شاشة موقع الأداة: Chrome مثبت مسبقاً على runners بتاعة
# ubuntu-latest، فمفيش حاجة بتتثبت. اللقطات تحسين مش شرط — أي فشل
# فيها بيتسجل تحذير والتشغيلة بتكمل بـ Pixabay بس.
CHROME_CANDIDATES = ["google-chrome", "google-chrome-stable",
                     "chromium", "chromium-browser"]
SCREENSHOT_TIMEOUT = 90  # ثواني كحد أقصى لكل لقطة

FALLBACK_TOOLS = [
    "Google Flow", "ChatGPT free", "Gemini", "Canva free", "CapCut",
    "Leonardo AI free", "Gamma", "Notion free", "Trello free", "Google Docs",
    "Google Sheets", "Pixabay", "Pexels", "Remove.bg", "ElevenLabs free",
    "Clipchamp", "Photopea", "Figma free", "Mailchimp free", "Google Forms",
    "Calendly free", "Buffer free", "Grammarly free", "DeepL free",
    "Perplexity", "Claude free", "Ideogram free", "Runway free",
    "HeyGen free", "Opus Clip free",
]

WORKDIR = os.path.dirname(os.path.abspath(__file__))
TOOLS_FILE = os.path.join(WORKDIR, "tools-list.md")
LAST_TOOL_FILE = os.path.join(WORKDIR, "last-tool-v2.txt")
CLIPS_DIR = os.path.join(WORKDIR, "clips")
SCREENSHOTS_DIR = os.path.join(WORKDIR, "shots")
VOICEOVER_FILE = os.path.join(WORKDIR, "voiceover.mp3")
SUBTITLES_FILE = os.path.join(WORKDIR, "subtitles-v2.ass")
VIDEO_FILE = os.path.join(WORKDIR, "video.mp4")
METADATA_FILE = os.path.join(WORKDIR, "metadata.json")

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s"
)
log = logging.getLogger("afkar-factory-v2")


class PipelineError(Exception):
    """خطأ في أي خطوة — يوقف المصنع كله برسالة واضحة."""


# ---------------------------------------------------------------------------
# أدوات مساعدة
# ---------------------------------------------------------------------------

def load_tools():
    """يقرأ أسماء الأدوات الـ 30 من tools-list.md."""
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
    log.info("last-tool-v2.txt updated: %s", tool_name)


def ffprobe_duration(path):
    """مدة ملف صوت/فيديو بالثواني (float)."""
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode != 0:
        raise PipelineError(f"ffprobe failed for {path}: {result.stderr[:300]}")
    return float(result.stdout.strip())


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
            # بيجبر جيميناي يرد JSON صالح (مش نص حر) — بيقلل أخطاء الفك
            "responseMimeType": "application/json",
        },
    }
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(GEMINI_URL, headers=headers,
                                 json=body, timeout=120)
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


# ---------------------------------------------------------------------------
# 1) جيميناي — اختيار الأداة + السكربت الطويل المنظم
# ---------------------------------------------------------------------------

def pick_tool_and_long_script(api_key, tools, last_tool, force_tool=None):
    """جيميناي يختار أداة مختلفة عن البارح ويكتب سكربت طويل منظم (JSON).

    السكربت 5 أقسام، حوالي 1200-1400 كلمة (8-12 دقيقة عند القراءة).
    """
    tool_list = ", ".join(tools)
    tool_instruction = (
        f"اختر أداة واحدة مختلفة من القائمة دي، وممنوع تختار الأداة دي: {last_tool}."
        if not force_tool else
        f"اكتب عن الأداة دي بالظبط: {force_tool}."
    )
    prompt = (
        "أنت كاتب سكربتات لقناة يوتيوب عربية اسمها (أفكار ببلاش) عن أدوات "
        "ومواقع مجانية، باللهجة المصرية، من غير ظهور أي شخص. "
        f"{tool_instruction} القائمة: {tool_list}. "
        "اكتب سكربت فيديو طويل (8-12 دقيقة عند القراءة بصوت عادي، حوالي "
        "1200-1400 كلمة) باللهجة المصرية، منظم في 5 أقسام. رد بـ JSON فقط، "
        "من غير أي نص زيادة، بهذا الشكل بالظبط: {\"tool_name\": \"اسم الأداة "
        "بالإنجليزي\", \"tool_url\": \"الرابط الرسمي لموقع الأداة على "
        "الإنترنت، لازم يبدأ بـ https://، مثلاً https://gamma.app/\", "
        "\"tool_name_ar\": \"اسم "
        "الأداة مكتوب بالحروف العربية عشان يتنطق صح في التعليق الصوتي، "
        "مثلاً Gamma = جاما و ChatGPT = تشات جي بي تي\", \"sections\": "
        "[{\"heading\": \"عنوان قصير للقسم\", \"text\": \"نص القسم\", "
        "\"search_keywords\": \"كلمات بحث إنجليزية قصيرة لفيديو خلفية مناسب "
        "للقسم\"}]}. الأقسام الخمسة بالترتيب: "
        "1) hook (80-100 كلمة): خطاف قوي في أول 5 ثواني — حقيقة مفاجئة أو "
        "مشكلة مؤلمة الأداة بتحلها، وقول للمشاهد هيتعلم إيه في الفيديو. "
        "2) what-it-does (300-350 كلمة): الأداة دي إيه وبتعمل إيه، وأحسن "
        "مميزاتها المجانية، ومين اللي تنفعه. "
        "3) how-to-use (320-370 كلمة): إزاي تستخدمها خطوة بخطوة بالترتيب، "
        "بأفعال واضحة المشاهد يقدر ينفذها. "
        "4) how-to-earn (320-370 كلمة): طرق واقعية تكسب بيها فلوس بالأداة "
        "دي، بأمثلة عملية وأرقام واقعية حيث أمكن، من غير مبالغة ولا وعود "
        "كاذبة. "
        "5) closing (80-100 كلمة): ملخص سريع في سطرين + دعوة للاشتراك "
        "ومتابعة القناة. "
        "قواعد: لهجة مصرية طبيعية كأنك بتتكلم مع صاحبك؛ اكتب أسماء الأدوات "
        "والمصطلحات الإنجليزية بالحروف العربية داخل النص المنطوق عشان "
        "النطق يطلع صح؛ التزم بعدد الكلمات المطلوب في كل قسم — لا تكتب أي "
        "قسم أقصر من الحد الأدنى المكتوب جنبه؛ رابط الأداة لازم يكون رابط "
        "الموقع الرسمي نفسه ويبدأ بـ https://؛ من غير إيموجي؛ من غير ماركداون."
    )
    retry_note = ""
    for attempt in range(1, 6):
        text = gemini_generate(api_key, prompt + retry_note,
                               temperature=0.8, max_tokens=6000)
        try:
            data = parse_gemini_json(
                text, ["tool_name", "sections"])
        except PipelineError as e:
            log.warning("Gemini reply was not valid JSON (%s), retrying...", e)
            retry_note = (" ملحوظة مهمة: ردك السابق لم يكن JSON صالحًا. "
                          "رد بـ JSON فقط من غير أي نص قبل أو بعد الأقواس.")
            continue
        tool = data["tool_name"].strip()
        if not force_tool and tool == last_tool:
            log.warning("Gemini picked yesterday's tool (%s), retrying...", tool)
            retry_note = (f" ملحوظة مهمة: الأداة {tool} كانت أداة البارح، "
                          "ممنوع تختارها. اختر أداة مختلفة من القائمة.")
            continue
        if tool not in tools:
            log.warning("Gemini picked '%s' (not in the %d-tool list), "
                        "retrying...", tool, len(tools))
            retry_note = (f" ملحوظة مهمة: الأداة {tool} مش في القائمة. "
                          "اختر أداة موجودة في القائمة بالظبط.")
            continue
        sections = data.get("sections") or []
        if len(sections) < 4:
            log.warning("Only %d sections (need 4-5), retrying...",
                        len(sections))
            retry_note = (" ملحوظة مهمة: ردك السابق كان فيه أقسام أقل من "
                          "المطلوب. اكتب الأقسام الخمسة كلها.")
            continue
        bad = [s for s in sections
               if not s.get("text") or not s.get("heading")]
        if bad:
            log.warning("Some sections lack text/heading, retrying...")
            retry_note = (" ملحوظة مهمة: بعض الأقسام في ردك السابق كانت "
                          "ناقصة نص أو عنوان. املأ كل قسم بنص وعنوان.")
            continue
        words = sum(len(s["text"].split()) for s in sections)
        log.info("Tool picked: %s (script %d words, %d sections)",
                 tool, words, len(sections))
        if not TARGET_WORDS_MIN <= words <= TARGET_WORDS_MAX:
            log.warning("Script is %d words (target %d-%d), retrying...",
                        words, TARGET_WORDS_MIN, TARGET_WORDS_MAX)
            # محاولة إصلاح بدل ما نرمي السكربت ونبدأ من الصفر: نطلب من
            # جيميناي يطوّل/يقصّر نفس السكربت لحد المدى المطلوب.
            repaired = try_repair_script(api_key, data, words)
            if repaired is not None:
                return repaired
            retry_note = (f" ملحوظة مهمة: سكربتك السابق كان {words} كلمة، "
                          f"والمطلوب بين {TARGET_WORDS_MIN} و"
                          f"{TARGET_WORDS_MAX} كلمة. "
                          f"{'اختصر السكربت' if words > TARGET_WORDS_MAX else 'طوّل السكربت'} "
                          "عشان يوصل للمدى المطلوب.")
            continue
        return data
    raise PipelineError(
        "Gemini kept returning an invalid or out-of-range script "
        "after 5 attempts.")


def try_repair_script(api_key, data, words):
    """يطلب من جيميناي يطوّل/يقصّر سكربت موجود بدل ما نبدأ من الصفر.

    يرجع السكربت المُصلح لو بقى صالحًا وفي المدى، وإلا None.
    """
    direction = "طوّل" if words < TARGET_WORDS_MIN else "اختصر"
    prompt = (
        f"السكربت ده {words} كلمة، والمطلوب بين {TARGET_WORDS_MIN} و"
        f"{TARGET_WORDS_MAX} كلمة. {direction} نفس السكربت (نفس الأداة ونفس "
        "عناوين الأقسام ونفس الأفكار) لحد ما يوصل للمدى المطلوب: كل قسم "
        "hook بين 80-100 كلمة، what-it-does بين 300-350، how-to-use بين "
        "320-370، how-to-earn بين 320-370، closing بين 80-100. رد بـ JSON "
        "فقط بنفس الشكل بالظبط، من غير أي نص زيادة. السكربت الحالي:\n"
        + json.dumps(data, ensure_ascii=False)
    )
    try:
        text = gemini_generate(api_key, prompt, temperature=0.7,
                               max_tokens=6000)
        fixed = parse_gemini_json(text, ["tool_name", "sections"])
    except PipelineError as e:
        log.warning("Script repair failed (%s), will retry fresh...", e)
        return None
    if fixed.get("tool_name", "").strip() != data["tool_name"].strip():
        log.warning("Repair changed the tool, discarding repair...")
        return None
    sections = fixed.get("sections") or []
    if len(sections) < 4:
        log.warning("Repair returned only %d sections, discarding...",
                    len(sections))
        return None
    if any(not s.get("text") or not s.get("heading") for s in sections):
        log.warning("Repair left empty sections, discarding...")
        return None
    fixed_words = sum(len(s["text"].split()) for s in sections)
    if not TARGET_WORDS_MIN <= fixed_words <= TARGET_WORDS_MAX:
        log.warning("Repair still %d words (target %d-%d), discarding...",
                    fixed_words, TARGET_WORDS_MIN, TARGET_WORDS_MAX)
        return None
    log.info("Script repaired: %d words (was %d)", fixed_words, words)
    return fixed


def write_metadata(api_key, tool_name, tool_url, script_text):
    """جيميناي يكتب عنوان ووصف وتاجات بالعربي لفيديو طويل."""
    prompt = (
        "اكتب بيانات نشر يوتيوب بالعربي لفيديو طويل (شرح كامل) عن أداة مجانية "
        f"اسمها: {tool_name}. ملخص السكربت: {script_text[:1200]}. رد بـ JSON "
        "فقط من غير أي نص زيادة، بهذا الشكل: {\"title\": \"عنوان جذاب "
        "بالعربي فيه اسم الأداة وكلمة مجاني وكلمة شرح كامل (أقل من 70 حرف)\", "
        "\"description\": \"وصف من 4-5 سطور بالعربي يشرح الأداة ويحط رابطها "
        f"{tool_url} ويدعو للاشتراك في قناة أفكار ببلاش\", \"tags\": "
        "[\"تاجات عربية قصيرة\", \"بالعربي\"]}"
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
# 2) Gemini TTS — تعليق صوتي فقرة فقرة
# ---------------------------------------------------------------------------

# إصلاحات نطق: كلمات جيميناي TTS بينطقها غلط — بنبعتها للصوت بالتشكيل
# الكامل عشان ينطقها صح. ده بيأثر على الصوت بس، مش على السكربت ولا
# على الترجمة المحروقة في الفيديو (بتفضل من غير تشكيل).
# القائمة بتكبر كل ما بيشوى يلاقي كلمة نطقها غلط.
PRONUNCIATION_FIXES = {
    "مزعجة": "مُزْعِجَة",
    "مزعج": "مُزْعِج",
    "الاصطناعي": "الاِصْطِنَاعِيّ",
    "اصطناعي": "اِصْطِنَاعِيّ",
    "الذكاء": "الذَّكَاء",
}


def fix_pronunciation(text):
    """يستبدل الكلمات المعروفة بصعوبة النطق بنسختها المشكّلة."""
    for wrong, fixed in PRONUNCIATION_FIXES.items():
        text = text.replace(wrong, fixed)
    return text


def tts_section(api_key, text, voice, out_mp3, retries=3):
    """يحوّل نص قسم واحد لصوت MP3 بـ Gemini TTS، ويرجع مدته بالثواني.

    لو فشل بعد المحاولات، بيرمي PipelineError — مفيش فيديو صامت أبداً.
    ملحوظة: أسماء أصوات جوجل بحروف صغيرة (charon مش Charon)، والـ API
    بيرفض الاسم بحرف كبير أحيانًا — فبنحوّل الاسم لحروف صغيرة هنا دايمًا.
    وبنشيل أي علامات تنصيص محيطة بالاسم لو وصلت من سطر الأوامر (كانت
    بتتبعت لجوجل حرفيًا وبتترفض رغم إن الاسم نفسه مسموح به).
    """
    voice = voice.strip().strip('"').strip("'").strip().lower()
    text = fix_pronunciation(text)
    body = json.dumps({
        "contents": [{"parts": [{"text": text}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}
        }
    }).encode()
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            resp = requests.post(TTS_URL, headers=headers, data=body, timeout=180)
            if resp.status_code == 429:
                # جوجل بيقيّد طلبات TTS المجانية: بعد طلبين ورا بعض بيرجع
                # 429. نستنى مدة أطول مع كل محاولة (60ث، 120ث، 180ث).
                wait = 60 * attempt
                log.warning("TTS rate-limited (429), waiting %ds", wait)
                time.sleep(wait)
                continue
            if not resp.ok:
                # جوجل بيرجع سبب الخطأ في جسم الرد — لازم يتسجل عشان نعرف
                # الغلط الحقيقي بدل "400 Bad Request" بس.
                log.warning("TTS HTTP %d: %s",
                            resp.status_code, resp.text[:800])
            resp.raise_for_status()
            data = resp.json()
            part = data["candidates"][0]["content"]["parts"][0]
            raw = base64.b64decode(part["inlineData"]["data"])
            pcm_path = out_mp3 + ".pcm"
            with open(pcm_path, "wb") as f:
                f.write(raw)
            result = subprocess.run(
                ["ffmpeg", "-y", "-f", "s16le", "-ar", "24000", "-ac", "1",
                 "-i", pcm_path, out_mp3],
                capture_output=True, text=True, timeout=120,
            )
            os.remove(pcm_path)
            if result.returncode != 0:
                raise PipelineError("ffmpeg PCM->MP3 failed: "
                                    + result.stderr[-500:])
            duration = ffprobe_duration(out_mp3)
            log.info("TTS section -> %s (%.1fs)", out_mp3, duration)
            return duration
        except (requests.RequestException, KeyError, IndexError) as e:
            last_err = e
            log.warning("TTS attempt %d/%d failed: %s", attempt, retries, e)
            time.sleep(10 * attempt)
    raise PipelineError(f"Gemini TTS failed after {retries} attempts: {last_err}")


def build_voiceover(api_key, sections, voice):
    """يولّد صوت كل قسم، ويدمجهم في voiceover.mp3، ويرجع مدة كل قسم.

    جوجل بيقيّد مكالمات TTS المجانية بعدد قليل في اليوم، فبندمج
    الأقسام الخمسة في 3 مكالمات بس بدل 5: [المقدمة + إيه هي الأداة]
    و[طريقة الاستخدام] و[طرق الربح + الخاتمة]. مدة كل قسم بتتقدر
    من مدة مجموعته بنسبة عدد الكلمات (الترجمة بتتوزع أصلاً بنسبة
    الكلمات، فالدقة كافية).
    """
    os.makedirs(WORKDIR, exist_ok=True)
    log.info("TTS voice being sent: %r", voice.strip().lower())
    if len(sections) == 5:
        groups = [[0, 1], [2], [3, 4]]
    else:
        groups = [[i] for i in range(len(sections))]
    section_files = []
    durations = [0.0] * len(sections)
    for gi, idxs in enumerate(groups):
        group_text = " ".join(sections[i]["text"] for i in idxs)
        words = [len(sections[i]["text"].split()) for i in idxs]
        log.info("TTS group %d sections=%s words=%d chars=%d",
                 gi, idxs, sum(words), len(group_text))
        log.info("TTS group %d text repr: %r", gi, group_text[:400])
        out = os.path.join(WORKDIR, f"voice-sec{gi}.mp3")
        dur = tts_section(api_key, group_text, voice, out)
        section_files.append(out)
        total_words = sum(words)
        for i, w in zip(idxs, words):
            durations[i] = dur * (w / total_words) if total_words else 0.0
        if gi < len(groups) - 1:
            log.info("Waiting 65s before next TTS group (rate-limit pacing)...")
            time.sleep(65)
    list_path = os.path.join(WORKDIR, "voice-list.txt")
    with open(list_path, "w", encoding="utf-8") as f:
        for p in section_files:
            f.write(f"file '{p}'\n")
    result = subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_path,
         "-c", "copy", VOICEOVER_FILE],
        capture_output=True, text=True, timeout=300,
    )
    if result.returncode != 0:
        raise PipelineError("Voiceover concat failed: " + result.stderr[-500:])
    total = ffprobe_duration(VOICEOVER_FILE)
    log.info("Voiceover built: %s (%.1fs total, %d sections)",
             VOICEOVER_FILE, total, len(sections))
    return durations, total


# ---------------------------------------------------------------------------
# 3) Pixabay — مقاطع خلفية لكل قسم
# ---------------------------------------------------------------------------

def pixabay_search(api_key, keywords, per_page=3):
    """يبحث في Pixabay عن فيديوهات، ويرجع روابط نسخة large."""
    params = {
        "key": api_key,
        "q": keywords,
        "per_page": per_page,
        "video_type": "film",
        "safesearch": "true",
    }
    resp = requests.get(PIXABAY_URL, params=params, timeout=30)
    resp.raise_for_status()
    urls = []
    for hit in resp.json().get("hits", []):
        videos = hit.get("videos", {})
        chosen = videos.get("large") or videos.get("medium") or videos.get("small")
        if chosen and chosen.get("url"):
            urls.append(chosen["url"])
    return urls


def fetch_background_clips(api_key, sections, tool_name):
    """يجيب مقاطع خلفية (روابط) — 3 من كل قسم + 3 باسم الأداة، من غير تكرار."""
    seen = set()
    urls = []
    queries = []
    for sec in sections:
        kw = (sec.get("search_keywords") or "").strip()
        if kw:
            queries.append(kw)
    queries.append(tool_name)
    for q in queries:
        try:
            for u in pixabay_search(api_key, q, per_page=3):
                if u not in seen:
                    seen.add(u)
                    urls.append(u)
        except requests.RequestException as e:
            log.warning("Pixabay search failed for '%s': %s", q, e)
    if not urls:
        raise PipelineError("Pixabay returned no background videos at all.")
    log.info("Background clips collected: %d", len(urls))
    return urls


def download_file(url, dest, timeout=180):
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
# 3b) لقطات شاشة حقيقية من موقع الأداة — الأداة نفسها على الشاشة
# ---------------------------------------------------------------------------
# القاعدة الذهبية هنا: اللقطات تحسين، مش شرط. أي حاجة تفشل (مفيش Chrome،
# رابط مش صالح، الموقع مردّش، الصورة طلعت فاضية) بتتسجل تحذير والتشغيلة
# بتكمل بـ Pixabay بس — مفيش PipelineError بيطلع من السكشن ده أبداً.

def validate_tool_url(url):
    """يفحص رابط الأداة اللي جاي من JSON السكربت. يرجع الرابط لو صالح
    للاستخدام (https:// + دومين فيه نقطة)، وإلا None — وساعتها مفيش
    لقطات، Pixabay بس."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url.startswith("https://"):
        return None
    host = url[len("https://"):].split("/")[0].split(":")[0]
    if "." not in host or len(host) < 4:
        return None
    return url


def find_chrome_binary():
    """يلاقي Chrome على الـ runner (مثبت مسبقاً في ubuntu-latest).
    ممكن يتجاوز بمتغير البيئة CHROME_BIN (مفيد للتجربة)."""
    override = os.environ.get("CHROME_BIN", "").strip()
    if override:
        return override
    for name in CHROME_CANDIDATES:
        path = shutil.which(name)
        if path:
            return path
    return None


def _valid_png(path, min_bytes=5000):
    """PNG حقيقي مش ملف فاضي أو ناتج فاشل (بصمة PNG + حجم معقول)."""
    try:
        if not os.path.exists(path) or os.path.getsize(path) < min_bytes:
            return False
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def _chrome_shot(chrome, url, out_png, width, height):
    """لقطة واحدة بـ headless Chrome. ترجع True لو طلع PNG صالح."""
    cmd = [chrome, "--headless=new", "--disable-gpu", "--no-sandbox",
           "--disable-dev-shm-usage", "--hide-scrollbars",
           "--force-device-scale-factor=1",
           f"--window-size={width},{height}",
           f"--screenshot={out_png}",
           "--virtual-time-budget=15000",
           "--timeout=60000", url]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=SCREENSHOT_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError) as e:
        log.warning("Chrome screenshot failed (%s): %s", out_png, e)
        return False
    if result.returncode != 0:
        log.warning("Chrome screenshot exit %d: %s", result.returncode,
                    (result.stderr or "")[:300])
    return _valid_png(out_png)


def _crop_band(src_png, out_png, y_offset):
    """يقص شريط 1920x1080 من لقطة طويلة عند الارتفاع y_offset."""
    result = subprocess.run(
        ["ffmpeg", "-y", "-i", src_png, "-vf",
         f"crop=1920:1080:0:{y_offset}", out_png],
        capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        log.warning("Crop failed for %s: %s", out_png, result.stderr[-200:])
        return False
    return _valid_png(out_png)


def capture_tool_screenshots(tool_url, out_dir):
    """يلتقط لقطتين من موقع الأداة الحقيقي: لقطة الشاشة العادية
    (1920x1080) + لقطة طويلة (1920x4000) بيتقص منها مشهد تاني تحت
    (أول 1080 بكسل بعد الشاشة الأولى). بيرجع قائمة صور (0 أو 1 أو 2) —
    وأي فشل بيرجع [] بهدوء، من غير ما يوقف التشغيلة."""
    if not tool_url:
        return []
    chrome = find_chrome_binary()
    if not chrome:
        log.warning("No Chrome binary found — skipping tool screenshots.")
        return []
    os.makedirs(out_dir, exist_ok=True)
    top_png = os.path.join(out_dir, "shot-top.png")
    tall_png = os.path.join(out_dir, "shot-tall.png")
    log.info("Capturing tool screenshots: %s", tool_url)
    got_top = _chrome_shot(chrome, tool_url, top_png, 1920, 1080)
    got_tall = _chrome_shot(chrome, tool_url, tall_png, 1920, 4000)
    views = []
    if got_top:
        views.append(top_png)
    elif got_tall:
        # اللقطة العادية فشلت — خد أول 1080 بكسل من اللقطة الطويلة
        band0 = os.path.join(out_dir, "shot-band0.png")
        if _crop_band(tall_png, band0, 0):
            views.append(band0)
    if got_tall:
        band1 = os.path.join(out_dir, "shot-band1.png")
        if _crop_band(tall_png, band1, 1080):
            views.append(band1)
    if not views:
        log.warning("Tool screenshots failed — continuing with Pixabay only.")
    else:
        log.info("Tool screenshots captured: %d view(s)", len(views))
    return views


def screenshot_to_segment(image_path, out_mp4, duration):
    """يحوّل لقطة PNG لمقطع فيديو بزوم بطيء (Ken Burns) على مدة duration.
    الزوم من 1.00 لـ 1.12 على طول المقطع، والمقطع بيطلع أطول بثانية
    من المطلوب عشان الـ render يقطعه قبل ما يعيد من الأول. بيرمي
    PipelineError لو فشل — المتصل بيتعامل معاه (بيتخطى اللقطة دي)."""
    frames = max(30, int(round((duration + 1.0) * 30)))
    inc = 0.12 / frames
    vf = ("zoompan=z='min(zoom+{:.6f},1.12)':x='iw/2-(iw/zoom/2)':"
          "y='ih/2-(ih/zoom/2)':d={:d}:s=1920x1080:fps=30".format(inc, frames))
    result = subprocess.run(
        ["ffmpeg", "-y", "-loop", "1", "-framerate", "30", "-i", image_path,
         "-vf", vf, "-frames:v", str(frames),
         "-c:v", "libx264", "-preset", "medium", "-crf", "20",
         "-pix_fmt", "yuv420p", out_mp4],
        capture_output=True, text=True, timeout=600)
    if result.returncode != 0:
        raise PipelineError("Screenshot zoompan failed for "
                            f"{image_path}: {result.stderr[-500:]}")
    dur = ffprobe_duration(out_mp4)
    log.info("Screenshot segment: %s (%.1fs)", out_mp4, dur)
    return dur


def interleave_screenshot_segments(clip_files, shot_images, durations, total):
    """يدخل مقاطع لقطات الشاشة في تسلسل المقاطع: مقطع اللقطة الأول في
    بداية قسم 'الأداة بتعمل إيه' (القسم 2) والتاني في بداية قسم 'إزاي
    تستخدمها' (القسم 3) — أول قسمين بيتكلموا عن الأداة نفسها على
    الشاشة. لو مفيش لقطات، أو أي حاجة فشلت، بيرجع قائمة المقاطع
    زي ما هي بالظبط."""
    if not shot_images:
        return clip_files
    try:
        n_pix = len(clip_files)
        n_final = n_pix + len(shot_images)
        if n_final == 0:
            return clip_files
        seg = ((total + (n_final - 1) * XFADE_SECONDS) / n_final
               if n_final > 1 else total)
        # مقاطع الزوم من اللقطات (كل لقطة فاشلة بتتخطى لوحدها)
        segments = []
        for i, img in enumerate(shot_images):
            out = os.path.join(WORKDIR, f"shot-seg{i}.mp4")
            try:
                screenshot_to_segment(img, out, seg)
                segments.append(out)
            except Exception as e:
                log.warning("Screenshot segment failed, skipping: %s", e)
        if not segments:
            return clip_files
        # أماكن الإدخال: بداية القسمين 2 و3 (index 1 و2) حسب مواقيت الصوت
        starts = []
        t = 0.0
        for sec_dur in durations:
            starts.append(t)
            t += sec_dur
        seg0 = ((total + (n_pix - 1) * XFADE_SECONDS) / n_pix
                if n_pix > 1 else total)
        targets = []
        for si in (1, 2):
            if si < len(starts):
                idx = int(starts[si] / seg0) if seg0 > 0 else 0
                targets.append(min(max(idx, 0), n_pix))
        targets = sorted(set(targets))
        result = list(clip_files)
        offset = 0
        for j, seg_path in enumerate(segments):
            pos = targets[j] + offset if j < len(targets) else len(result)
            pos = min(max(pos, 0), len(result))
            result.insert(pos, seg_path)
            offset += 1
        log.info("Interleaved %d screenshot segment(s) at positions %s",
                 len(segments), targets[:len(segments)])
        return result
    except Exception as e:
        log.warning("Screenshot interleave failed, using Pixabay only: %s", e)
        return clip_files


def make_fake_screenshots(out_dir):
    """لقطات وهمية للـ dry-run (من غير نت): صورتين 1920x1080 بألوان
    مختلفة عشان نختبر نفس مسار اللقطات والمقاطع."""
    os.makedirs(out_dir, exist_ok=True)
    fake = []
    for i, color in enumerate(["0xffffff", "0xe8f0fe"]):
        p = os.path.join(out_dir, f"fake-shot{i}.png")
        result = subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i",
             f"color=c={color}:s=1920x1080:d=1",
             "-vf", "format=yuv420p,"
                    "drawbox=x=200:y=200:w=1520:h=200:color=0x1a73e8:t=fill,"
                    "drawbox=x=200:y=500:w=1000:h=80:color=0x333333:t=fill",
             "-frames:v", "1", p],
            capture_output=True, text=True, timeout=60)
        if result.returncode == 0 and _valid_png(p):
            fake.append(p)
        else:
            log.warning("Fake screenshot %d failed, skipping", i)
    return fake


# ---------------------------------------------------------------------------
# 4) الترجمة ASS — مواقيت مبنية على مدة الصوت الفعلية
# ---------------------------------------------------------------------------

def ass_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_subtitles(tool_name, sections, durations):
    """يبني ملف ASS: عنوان الأداة أول 3 ثواني، عنوان كل قسم في بدايته،
    وبعدين كلام السكربت متقسم أسطر قصيرة (~8 كلمات) متوزعة على مدة الصوت
    الفعلية للقسم حسب عدد الكلمات. بيرجع (نص ASS، المدة الكلية)."""
    events = [f"Dialogue: 0,{ass_time(0)},{ass_time(3)},Title,,0,0,0,,{tool_name}"]
    t = 0.0
    for sec, dur in zip(sections, durations):
        heading = sec["heading"]
        events.append(
            f"Dialogue: 0,{ass_time(t)},{ass_time(min(t + 3.0, t + dur))},"
            f"Heading,,0,0,0,,{heading}")
        words = sec["text"].split()
        lines = [" ".join(words[i:i + 8]) for i in range(0, len(words), 8)]
        total_words = max(1, len(words))
        cursor = t
        for line in lines:
            line_dur = max(1.5, dur * len(line.split()) / total_words)
            end = min(cursor + line_dur, t + dur)
            if end <= cursor:
                continue
            events.append(
                f"Dialogue: 0,{ass_time(cursor)},{ass_time(end)},"
                f"Default,,0,0,0,,{line}")
            cursor = end
        t += dur
    total_duration = t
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
        "Style: Heading,Noto Naskh Arabic,44,&H0000C8FF,&H000000FF,"
        "&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,0,8,10,10,160,1\n"
        "\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
        "Effect, Text\n"
        + "\n".join(events)
        + "\n"
    )
    log.info("Subtitles built: %d events, total duration %.1fs",
             len(events), total_duration)
    return ass, total_duration


# ---------------------------------------------------------------------------
# 5) التركيب بالـ ffmpeg — xfade انسيابي + ترجمة + صوت
# ---------------------------------------------------------------------------

def render_video(clip_files, total_duration, voiceover_path):
    """يركّب الفيديو النهائي: xfade بين المقاطع + الترجمة + التعليق الصوتي.

    clip_files: قائمة ملفات فيديو الخلفية (كل واحد هيتكرر لحد ما يملا حصته).
    total_duration: المدة الكلية = مدة الصوت.
    """
    n = len(clip_files)
    fade = XFADE_SECONDS
    # مدة كل مقطع قبل التداخل — بحيث المدة النهائية = total_duration بالظبط
    seg = (total_duration + (n - 1) * fade) / n if n > 1 else total_duration
    log.info("Rendering: %d clips, %.1fs each (with %.1fs xfade), total %.1fs",
             n, seg, fade, total_duration)

    cmd = ["ffmpeg", "-y"]
    inputs = []
    if n == 0:
        # احتياطي: خلفية لون واحد لو مفيش مقاطع خالص
        cmd += ["-f", "lavfi", "-i",
                f"color=c=0x0a1628:s=1920x1080:d={total_duration:.1f}"]
        inputs.append("color")
    else:
        for f in clip_files:
            cmd += ["-stream_loop", "-1", "-t", f"{seg:.2f}", "-i", f]
    cmd += ["-i", voiceover_path]

    # فلتر الفيديو
    filters = []
    if n == 0:
        filters.append("[0:v]format=yuv420p,setpts=PTS-STARTPTS,fps=30[v0]")
        last = "v0"
    else:
        for i in range(n):
            filters.append(
                f"[{i}:v]scale=1920:1080:force_original_aspect_ratio=increase,"
                f"crop=1920:1080,format=yuv420p,setpts=PTS-STARTPTS,fps=30[v{i}]")
        last = "v0"
        for k in range(1, n):
            offset = k * (seg - fade)
            filters.append(
                f"[{last}][v{k}]xfade=transition=fade:duration={fade:.1f}:"
                f"offset={offset:.2f}[x{k}]")
            last = f"x{k}"
    # الترجمة + تلاشي الدخول والخروج
    fontdir = "fonts"
    subs = f"subtitles=filename={SUBTITLES_FILE}"
    if os.path.isdir(fontdir):
        subs += f":fontsdir={fontdir}"
    filters.append(
        f"[{last}]{subs},"
        f"fade=t=in:st=0:d=1,"
        f"fade=t=out:st={max(1.0, total_duration - 1):.1f}:d=1[vout]")
    # الصوت: تلاشي دخول وخروج خفيف
    audio_idx = n if n > 0 else 1
    filters.append(
        f"[{audio_idx}:a]afade=t=in:st=0:d=1,"
        f"afade=t=out:st={max(1.0, total_duration - 1):.1f}:d=1[aout]")

    cmd += ["-filter_complex", ";".join(filters),
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            "-t", f"{total_duration:.1f}", "-movflags", "+faststart",
            VIDEO_FILE]
    log.info("ffmpeg filter: %s", ";".join(filters)[:400] + "...")
    result = subprocess.run(cmd, cwd=WORKDIR, capture_output=True,
                            text=True, timeout=1500)
    if result.returncode != 0:
        raise PipelineError("ffmpeg render failed:\n"
                            + (result.stderr or result.stdout)[-2000:])
    if not os.path.exists(VIDEO_FILE) or os.path.getsize(VIDEO_FILE) < 100_000:
        raise PipelineError("Render finished but video.mp4 is missing or tiny.")
    log.info("Rendered %s (%d bytes)", VIDEO_FILE, os.path.getsize(VIDEO_FILE))


# ---------------------------------------------------------------------------
# 6) الرفع على يوتيوب — Private بس
# ---------------------------------------------------------------------------

def upload_to_youtube(title, description, tags):
    """يرفع video.mp4 على يوتيوب بحالة private، باستخدام الـ refresh token."""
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
    "tool_name": "Gamma",
    "tool_url": "https://gamma.app/",
    "tool_name_ar": "جاما",
    "sections": [
        {"heading": "الخطاف",
         "text": "عايز تعمل بريزنتيشن احترافي في دقيقة واحدة من غير ما تدفع جنيه؟ "
                 "النهاردة هوريك أداة مجانية بتعمل كده بالذكاء الاصطناعي، "
                 "وهقولك إزاي تكسب منها فلوس.",
         "search_keywords": "business presentation office"},
        {"heading": "الأداة بتعمل إيه",
         "text": "جاما أداة مجانية بتعمل عروض تقديمية ومواقع وصفحات بالذكاء "
                 "الاصطناعي. كل اللي عليك إنك تكتب فكرة العرض، وهي تطلعهولك "
                 "جاهز بالصور والتنسيق في ثواني، وتقدر تعدل فيه براحتك.",
         "search_keywords": "creative workspace laptop"},
        {"heading": "إزاي تكسب منها",
         "text": "تقدر تعمل عروض تقديمية للشركات الصغيرة وتاخد مقابل مادي، "
                 "أو تعمل قوالب جاهزة وتبيعها، أو تشرح الأداة في فيديوهات "
                 "وتكسب من المشاهدات. ابدأ النهاردة وجرّب بنفسك.",
         "search_keywords": "money growth success"},
    ],
}


def main():
    parser = argparse.ArgumentParser(description="Afkar Bebalash long video factory v2")
    parser.add_argument("--dry-run", action="store_true",
                        help="تجربة من غير أي اتصال: بيانات عينة + تركيب حقيقي")
    parser.add_argument("--force-tool", default=None,
                        help="يجبر أداة معينة من القائمة (للتجربة اليدوية)")
    parser.add_argument("--skip-upload", action="store_true",
                        help="يركّب الفيديو بس من غير ما يرفعه على يوتيوب")
    parser.add_argument("--voice", default=TTS_VOICE,
                        help=f"صوت التعليق (الافتراضي: {TTS_VOICE})")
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
            picked["tool_name"] = "Canva free"
        meta = {
            "title": "جاما مجاني 100% — اعمل بريزنتيشن احترافي في ثواني (شرح كامل)",
            "description": "شرح أداة Gamma المجانية من قناة أفكار ببلاش.",
            "tags": ["أدوات مجانية", "ذكاء اصطناعي", "جاما"],
        }
        # صوت تجريبي (نغمة) بدل الـ TTS + خلفيات ملونة بدل Pixabay
        sections = picked["sections"]
        durations = [8.0, 10.0, 8.0]
        total = sum(durations)
        result = subprocess.run(
            ["ffmpeg", "-y", "-f", "lavfi", "-i",
             f"sine=frequency=440:duration={total:.1f}",
             "-c:a", "libmp3lame", "-q:a", "4", VOICEOVER_FILE],
            capture_output=True, text=True, timeout=120,
        )
        if result.returncode != 0:
            raise PipelineError("Dry-run tone failed: " + result.stderr[-500:])
        os.makedirs(CLIPS_DIR, exist_ok=True)
        clip_files = []
        for i, color in enumerate(["0x0a1628", "0x1a2f4a", "0x2a1a3a"]):
            p = os.path.join(CLIPS_DIR, f"clip{i}.mp4")
            result = subprocess.run(
                ["ffmpeg", "-y", "-f", "lavfi", "-i",
                 f"color=c={color}:s=1920x1080:d=30",
                 "-vf", "format=yuv420p", "-t", "30", p],
                capture_output=True, text=True, timeout=120,
            )
            if result.returncode != 0:
                raise PipelineError("Dry-run clip failed: " + result.stderr[-500:])
            clip_files.append(p)
        # لقطات شاشة وهمية (من غير نت) عشان نختبر نفس مسار المقاطع
        shot_images = make_fake_screenshots(SCREENSHOTS_DIR)
    else:
        if not gemini_key:
            raise PipelineError("Missing secret GEMINI_API_KEY.")
        if not pixabay_key:
            raise PipelineError("Missing secret PIXABAY_API_KEY.")
        picked = pick_tool_and_long_script(gemini_key, tools, last_tool,
                                           force_tool=args.force_tool)
        sections = picked["sections"]
        # لقطات شاشة حقيقية من موقع الأداة نفسه (فشلها لا يوقف التشغيلة)
        tool_url = validate_tool_url(picked.get("tool_url"))
        shot_images = (capture_tool_screenshots(tool_url, SCREENSHOTS_DIR)
                       if tool_url else [])
        if not tool_url:
            log.info("No valid tool_url — skipping tool screenshots.")
        # التعليق الصوتي فقرة فقرة
        durations, total = build_voiceover(gemini_key, sections, args.voice)
        # مقاطع الخلفية
        clip_urls = fetch_background_clips(pixabay_key, sections,
                                           picked["tool_name"])
        n_want = max(1, int(total // CLIP_TARGET_SECONDS) + 1)
        os.makedirs(CLIPS_DIR, exist_ok=True)
        clip_files = []
        for i, url in enumerate(clip_urls[:n_want]):
            dest = os.path.join(CLIPS_DIR, f"clip{i}.mp4")
            try:
                download_file(url, dest)
                clip_files.append(dest)
            except Exception as e:
                log.warning("Clip download failed, skipping: %s", e)
        if not clip_files:
            log.warning("No clips downloaded — falling back to solid color.")
        # الميتاداتا (العنوان والوصف)
        full_script = "\n".join(s["text"] for s in sections)
        meta = write_metadata(gemini_key, picked["tool_name"],
                              picked.get("tool_url", ""), full_script)

    # الترجمة + التركيب
    sections = picked["sections"]
    if args.dry_run:
        durations = [8.0, 10.0, 8.0]
        total = sum(durations)
    # لقطات الشاشة بتتداخل مع مقاطع الخلفية (لو مفيش لقطات، مفيش أي تغيير)
    if shot_images:
        clip_files = interleave_screenshot_segments(clip_files, shot_images,
                                                    durations, total)
    ass_text, total_duration = build_subtitles(picked["tool_name"], sections,
                                               durations)
    with open(SUBTITLES_FILE, "w", encoding="utf-8") as f:
        f.write(ass_text)
    render_video(clip_files, total_duration, VOICEOVER_FILE)

    # الرفع (يتخطى في الـ dry-run أو مع --skip-upload)
    video_id = None
    if not args.dry_run and not args.skip_upload:
        video_id = upload_to_youtube(meta["title"], meta["description"],
                                     meta["tags"])
    else:
        log.info("Upload skipped (dry-run / --skip-upload)")

    # حفظ الحالة: آخر أداة + الميتاداتا
    write_last_tool(picked["tool_name"])
    words = sum(len(s["text"].split()) for s in sections)
    metadata = {
        "tool_name": picked["tool_name"],
        "tool_url": picked.get("tool_url", ""),
        "tool_screenshots": len(shot_images),
        "title": meta["title"],
        "description": meta["description"],
        "tags": meta["tags"],
        "duration_seconds": round(total_duration, 1),
        "script_words": words,
        "voice": args.voice,
        "video_file": "video.mp4",
        "youtube_video_id": video_id,
        "youtube_url": (f"https://www.youtube.com/watch?v={video_id}"
                        if video_id else None),
        "privacy": "private",
    }
    with open(METADATA_FILE, "w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)
    log.info("Done. Tool: %s | %d words | %.1fs | YouTube: %s",
             picked["tool_name"], words, total_duration, metadata["youtube_url"])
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
