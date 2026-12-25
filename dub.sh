#!/usr/bin/env bash
# story-motion-studio 一键 Breeze TTS 2 视频配音 + 字幕对齐入口（macOS / Linux）
# 内置 explainer_gold（黄金语速科普女解说）256 KB 锁定母带；首次使用自动下载预编译运行库与 GGUF 权重。
# 用法：
#   bash dub.sh --demo
#   bash dub.sh --video demo.mp4 --script lines.txt
#   bash dub.sh --video demo.mp4 --text "第一句。第二句。"
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd -P)"
VPY="$ROOT/.venv/bin/python"

if [ ! -x "$VPY" ]; then
  PY_BIN="$(command -v python3 || command -v python || true)"
  if [ -z "$PY_BIN" ]; then
    echo "[ERROR] 未检测到 Python 3.10+" >&2
    exit 1
  fi
  echo "-> 首次运行，自动安装隔离依赖..."
  "$PY_BIN" "$ROOT/studio/engine/doctor.py" --install
  [ -x "$VPY" ] || VPY="$PY_BIN"
fi

DEMO=0
VIDEO=""
SCRIPT=""
TEXT=""
VOICE="explainer_gold"
PROVIDER="breeze"
QUANT="q8_0"
REF_AUDIO=""
REF_TEXT=""
DEVICE="auto"
PER_BEAT=0
BGM=""
BGM_GAIN="-9.5"
BURN_SUBS=1
MUTE_VIDEO=0
VER="v1"

while [ $# -gt 0 ]; do
  case "$1" in
    --demo) DEMO=1; shift ;;
    --video) VIDEO="$2"; shift 2 ;;
    --script) SCRIPT="$2"; shift 2 ;;
    --text) TEXT="$2"; shift 2 ;;
    --voice) VOICE="$2"; shift 2 ;;
    --provider) PROVIDER="$2"; shift 2 ;;
    --quant) QUANT="$2"; shift 2 ;;
    --ref-audio) REF_AUDIO="$2"; shift 2 ;;
    --ref-text) REF_TEXT="$2"; shift 2 ;;
    --device) DEVICE="$2"; shift 2 ;;
    --per-beat) PER_BEAT=1; shift ;;
    --bgm) BGM="$2"; shift 2 ;;
    --bgm-gain-db) BGM_GAIN="$2"; shift 2 ;;
    --no-burn-subs) BURN_SUBS=0; shift ;;
    --mute-video) MUTE_VIDEO=1; shift ;;
    --ver) VER="$2"; shift 2 ;;
    *) echo "未知参数: $1" >&2; exit 1 ;;
  esac
done

if [ "$DEMO" -eq 1 ]; then
  exec "$VPY" "$ROOT/studio/engine/compose_v3.py" "$ROOT/studio/content/v3_showcase_vo.json" \
    --provider "$PROVIDER" --voice "$VOICE" --ver "$VER"
fi

if [ -z "$SCRIPT" ] && [ -z "$TEXT" ]; then
  echo "请至少指定 --demo、--script <台词.txt或剧本.json> 或 --text \"台词\"。" >&2
  exit 1
fi

ARGS=("$ROOT/studio/voice/voice_harness.py")
if [ -n "$SCRIPT" ]; then
  ARGS+=("$SCRIPT")
else
  ARGS+=(--text "$TEXT")
fi
ARGS+=(--provider "$PROVIDER" --speaker "$VOICE" --quant "$QUANT" --device "$DEVICE" --ver "$VER")
[ -n "$REF_AUDIO" ] && ARGS+=(--ref-audio "$REF_AUDIO")
[ -n "$REF_TEXT" ] && ARGS+=(--ref-text "$REF_TEXT")
[ "$PER_BEAT" -eq 1 ] && ARGS+=(--per-beat)
if [ -n "$VIDEO" ]; then
  ARGS+=(--video "$VIDEO" --mode fit-video)
  [ "$BURN_SUBS" -eq 1 ] && ARGS+=(--burn-subs)
fi
if [ -n "$BGM" ]; then
  ARGS+=(--bgm "$BGM" --bgm-gain-db "$BGM_GAIN")
elif [ "$MUTE_VIDEO" -eq 1 ]; then
  ARGS+=(--mute-video)
fi

exec "$VPY" "${ARGS[@]}"
