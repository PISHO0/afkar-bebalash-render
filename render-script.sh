#!/bin/bash
# render-script.sh — تركيب فيديو "أفكار ببلاش" باستخدام ffmpeg
# الاستخدام:
#   ./render-script.sh background.mp4 subtitles.ass output.mp4 [duration_seconds]
#
# اللي بيعمله:
#   1. ياخد فيديو الخلفية ويكرره (loop) لحد ما يوصل للمدة المطلوبة.
#   2. يقصّه ويظبطه على 1920x1080 (قص من النص عشان مفيش تشويه).
#   3. يحرق الترجمة العربية (ASS) في الفيديو بخط Noto Naskh Arabic،
#      والخط لازم يكون في مجلد fonts/ جنب السكربت (الـ workflow بينزله).
#   4. يعمل fade in في أول ثانية و fade out في آخر ثانية.
#   5. يطلع MP4 نهائي (H.264 + AAC) جاهز ليوتيوب، من غير صوت
#      (التعليق الصوتي خطوة منفصلة — شوف SETUP.md).
#
# ملاحظة عن العربي: فلتر subtitles في ffmpeg بيستخدم libass،
# وده بيشكّل الحروف العربية صح (متصلة ومن اليمين للشمال)
# طول ما الخط المذكور في ملف ASS موجود في fontsdir.

set -euo pipefail

BG="${1:?Usage: $0 background.mp4 subtitles.ass output.mp4 [duration]}"
SUBS="${2:?Usage: $0 background.mp4 subtitles.ass output.mp4 [duration]}"
OUT="${3:?Usage: $0 background.mp4 subtitles.ass output.mp4 [duration]}"
DURATION="${4:-75}"

# لو مجلد الخطوط موجود، استخدمه؛ ولو لأ، اعتمد على خطوط النظام.
FONTDIR="fonts"
if [ -d "$FONTDIR" ]; then
  SUBS_FILTER="subtitles=filename=${SUBS}:fontsdir=${FONTDIR}"
else
  SUBS_FILTER="subtitles=filename=${SUBS}"
fi

# مدة التلاشي (fade) بالثواني
FADE=1

ffmpeg -y \
  -stream_loop -1 -i "$BG" \
  -t "$DURATION" \
  -vf "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,${SUBS_FILTER},fade=t=in:st=0:d=${FADE},fade=t=out:st=$((DURATION - FADE)):d=${FADE}" \
  -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p \
  -movflags +faststart \
  -an \
  "$OUT"

echo "Done: $OUT"
ffprobe -v error -show_entries stream=width,height,duration,codec_name -of default=noprint_wrappers=1 "$OUT"
