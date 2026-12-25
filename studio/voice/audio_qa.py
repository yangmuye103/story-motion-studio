#!/usr/bin/env python3
"""声学质检、静音裁切、响度统一、BGM 自动闪避混音与跨平台 SRT/ASS 字幕对齐生成模块。"""
import math
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf

from normalize import split_subtitle_lines, visual_char_count
from providers import STUDIO, TARGET_SR, ffmpeg_exe

BUNDLED_FONTS_DIR = os.path.join(STUDIO, "runtime", "fonts")


def pick_subtitle_font() -> Tuple[str, Optional[str]]:
    """按平台挑选可用的中文字体；优先配合仓库内置 NotoSansSC-VF.ttf，杜绝跨平台方块字。"""
    bundled_ttf = os.path.join(BUNDLED_FONTS_DIR, "NotoSansSC-VF.ttf")
    if sys.platform == "win32":
        return "Microsoft YaHei", None
    if sys.platform == "darwin":
        return "PingFang SC", BUNDLED_FONTS_DIR if os.path.exists(bundled_ttf) else None
    if os.path.exists(bundled_ttf):
        return "Noto Sans SC", BUNDLED_FONTS_DIR
    return "Noto Sans CJK SC", None


def probe_media(path: str) -> Dict[str, Any]:
    """用 ffmpeg -i 解析媒体时长、宽高与音轨存在性（兼容无 ffprobe 环境）。"""
    r = subprocess.run(
        [ffmpeg_exe(), "-hide_banner", "-i", path],
        capture_output=True, text=True, encoding="utf-8", errors="ignore",
    )
    stderr = r.stderr or ""
    dur = 0.0
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m:
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    width, height = 1920, 1080
    mv = re.search(r"Stream\s+#\d+:\d+.*:\s*Video:.*?(\d{2,5})x(\d{2,5})", stderr)
    if mv:
        width, height = int(mv.group(1)), int(mv.group(2))
    has_audio = bool(re.search(r"Stream\s+#\d+:\d+.*:\s*Audio:", stderr))
    return {"dur": round(dur, 3), "has_audio": has_audio, "width": width, "height": height}


def _atempo_chain(tempo: float) -> str:
    """将任意加速倍率拆成 ffmpeg atempo 合法的链式参数（每级 0.5–2.0）。"""
    parts: List[str] = []
    t = max(0.25, float(tempo))
    while t > 2.0:
        parts.append("atempo=2.0")
        t /= 2.0
    while t < 0.5:
        parts.append("atempo=0.5")
        t /= 0.5
    parts.append(f"atempo={t:.4f}")
    return ",".join(parts)


def fit_wav_to_slot(in_wav: str, out_wav: str, max_dur: float) -> Tuple[float, float]:
    """若音频超出镜头时间槽，使用 ffmpeg atempo 无变调压缩至 max_dur 内。返回 (新时长, 倍率)。"""
    cur_dur = float(sf.info(in_wav).duration)
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    if max_dur <= 0.1 or cur_dur <= max_dur:
        if os.path.abspath(in_wav) != os.path.abspath(out_wav):
            shutil.copy2(in_wav, out_wav)
        return round(cur_dur, 3), 1.0

    tempo = cur_dur / max_dur
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_wav,
        "-af", _atempo_chain(tempo),
        "-ar", str(TARGET_SR), "-ac", "1", "-c:a", "pcm_s16le",
        out_wav,
    ]
    subprocess.run(cmd, check=True)
    return round(float(sf.info(out_wav).duration), 3), round(tempo, 2)


def extract_video_audio(video_mp4: str, out_wav: str) -> str:
    """抽取视频原音轨为 44100 Hz 立体声 WAV 供自动闪避混音。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", video_mp4,
        "-vn", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
        out_wav,
    ]
    subprocess.run(cmd, check=True)
    return out_wav


def _dbfs(x: float) -> float:
    return 20.0 * math.log10(max(x, 1e-7))


def trim_and_pad_wav(
    in_wav: str,
    out_wav: str,
    lead_pad: float = 0.12,
    trail_pad: float = 0.28,
    silence_db: float = -42.0,
) -> Dict[str, float]:
    """裁掉首尾多余静音，补上稳定气口并做峰值防爆音保护。"""
    data, sr = sf.read(in_wav, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    if sr != TARGET_SR:
        raise ValueError(f"期望采样率 {TARGET_SR}，收到 {sr}")

    hop = max(1, int(0.01 * sr))
    n_frames = max(1, len(data) // hop)
    frames = data[: n_frames * hop].reshape(n_frames, hop)
    rms_per_frame = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
    active = np.where(rms_per_frame > (10.0 ** (silence_db / 20.0)))[0]

    if len(active) > 0:
        start_idx = max(0, int(active[0]) * hop - int(0.02 * sr))
        end_idx = min(len(data), int(active[-1] + 1) * hop + int(0.04 * sr))
        core = data[start_idx:end_idx]
    else:
        core = data

    peak = float(np.max(np.abs(core))) if len(core) else 0.0
    if peak > 0.95:
        core = core * (0.84 / peak)

    lead_arr = np.zeros(int(round(lead_pad * sr)), dtype=np.float32)
    trail_arr = np.zeros(int(round(trail_pad * sr)), dtype=np.float32)
    out = np.concatenate([lead_arr, core, trail_arr]) if len(core) else np.concatenate([lead_arr, trail_arr])

    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    sf.write(out_wav, out, sr, subtype="PCM_16")
    return {"dur_sec": round(len(out) / sr, 3), "speech_dur_sec": round(len(core) / sr, 3)}


def inspect_audio(wav_path: str, raw_text: str, lead_pad: float = 0.12, trail_pad: float = 0.28) -> Dict:
    """硬声学质检：检测静音、爆音、语速过快（吞字截断）与语速过慢（复读异常）。"""
    data, sr = sf.read(wav_path, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    dur = len(data) / sr if sr else 0.0
    speech_dur = max(0.01, dur - lead_pad - trail_pad)

    rms = float(np.sqrt(np.mean(data ** 2) + 1e-12)) if len(data) else 0.0
    peak = float(np.max(np.abs(data))) if len(data) else 0.0
    rms_db = round(_dbfs(rms), 1)
    peak_db = round(_dbfs(peak), 1)

    hop = max(1, int(0.02 * sr))
    n_frames = len(data) // hop
    max_gap = 0.0
    if n_frames > 2:
        lead_f = int(lead_pad / 0.02)
        trail_f = max(lead_f + 1, n_frames - int(trail_pad / 0.02))
        inner = data[lead_f * hop : trail_f * hop]
        nf = len(inner) // hop
        if nf > 0:
            fr_rms = np.sqrt(np.mean(inner[: nf * hop].reshape(nf, hop) ** 2, axis=1) + 1e-12)
            silent = fr_rms < (10.0 ** (-44.0 / 20.0))
            run = 0
            for s in silent:
                run = run + 1 if s else 0
                if run * 0.02 > max_gap:
                    max_gap = run * 0.02

    eff_chars = visual_char_count(raw_text)
    cps = round(eff_chars / speech_dur, 2)

    reasons: List[str] = []
    status = "PASS"
    if dur < 0.35:
        status = "FAIL"
        reasons.append(f"音频过短({dur:.2f}s)")
    if rms_db < -38.0:
        status = "FAIL"
        reasons.append(f"音量过低/近静音({rms_db}dBFS)")
    if eff_chars >= 4 and cps < 1.8:
        status = "FAIL"
        reasons.append(f"语速过慢/疑复读({cps}字/s)")
    elif eff_chars >= 4 and cps > 7.5:
        status = "FAIL"
        reasons.append(f"语速过快/疑吞字({cps}字/s)")

    if status == "PASS":
        if eff_chars >= 4 and (cps < 2.5 or cps > 6.2):
            status = "WARN"
            reasons.append(f"语速略偏离舒适区({cps}字/s)")
        if max_gap > 1.6:
            status = "WARN"
            reasons.append(f"句中停顿较长({max_gap:.2f}s)")

    return {
        "status": status,
        "reasons": reasons,
        "dur_sec": round(dur, 3),
        "speech_dur_sec": round(speech_dur, 3),
        "rms_db": rms_db,
        "peak_db": peak_db,
        "chars": eff_chars,
        "chars_per_sec": cps,
        "max_internal_gap_sec": round(max_gap, 2),
    }


def build_vo_master(segments: List[Dict], total_dur: float, out_wav: str, normalize_lufs: bool = True) -> str:
    """按 timeline 精确起点拼装整条配音轨，导出全平台通用 44.1kHz 立体声纯净 PCM-16 WAV。"""
    sr = TARGET_SR
    n_total = max(int(round(total_dur * sr)), 1)
    canvas = np.zeros(n_total, dtype=np.float32)

    for seg in segments:
        wav_p = seg["wav"]
        if not os.path.exists(wav_p):
            continue
        data, s_sr = sf.read(wav_p, dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        if s_sr != sr:
            raise ValueError(f"{wav_p} 采样率异常: {s_sr}")
        start_idx = int(round(float(seg["start"]) * sr))
        end_idx = min(n_total, start_idx + len(data))
        if end_idx > start_idx:
            canvas[start_idx:end_idx] += data[: end_idx - start_idx]

    canvas = np.clip(canvas, -0.99, 0.99)
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    raw_wav = out_wav + ".raw.wav"
    sf.write(raw_wav, canvas, sr, subtype="PCM_16")

    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", raw_wav]
    if normalize_lufs:
        cmd += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    cmd += [
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
        "-map_metadata", "-1", "-fflags", "+bitexact",
        out_wav,
    ]
    subprocess.run(cmd, check=True)
    os.remove(raw_wav)
    return out_wav


def export_mp3(in_wav: str, out_mp3: str, bitrate: str = "192k") -> str:
    """将 WAV 导出为全平台通用的 44100 Hz 立体声 MP3，方便直接试听与分发。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_mp3)), exist_ok=True)
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_wav,
        "-ar", "44100", "-ac", "2", "-c:a", "libmp3lame", "-b:a", bitrate,
        out_mp3,
    ]
    subprocess.run(cmd, check=True)
    return out_mp3


def mix_with_bgm_ducking(
    vo_wav: str,
    bgm_wav: str,
    out_wav: str,
    total_dur: float,
    bgm_gain_db: float = -8.0,
) -> str:
    """将人声与背景音乐/拟音混音：有人声时通过 sidechaincompress 自动闪避压低底轨。"""
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    bgm_vol = round(10.0 ** (bgm_gain_db / 20.0), 4)
    fc = (
        f"[1:a]aloop=loop=-1:size=2e+09,atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
        f"volume={bgm_vol},aformat=sample_rates=44100:channel_layouts=stereo[bgm];"
        f"[0:a]atrim=0:{total_dur:.3f},asetpts=PTS-STARTPTS,"
        f"aformat=sample_rates=44100:channel_layouts=stereo,asplit=2[vo_sc][vo_mix];"
        f"[bgm][vo_sc]sidechaincompress=threshold=0.03:ratio=8:attack=25:release=260:makeup=1[bgm_duck];"
        f"[vo_mix][bgm_duck]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[out]"
    )
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", vo_wav,
        "-i", bgm_wav,
        "-filter_complex", fc,
        "-map", "[out]",
        "-c:a", "pcm_s16le", "-ar", "44100",
        out_wav,
    ]
    subprocess.run(cmd, check=True)
    return out_wav


def mux_video_with_audio(
    video_mp4: str,
    audio_wav: str,
    out_mp4: str,
    srt_path: Optional[str] = None,
    ass_path: Optional[str] = None,
    burn_subs: bool = False,
    target_dur: Optional[float] = None,
    fonts_dir: Optional[str] = None,
) -> str:
    """将配音/混音音轨封装进 MP4；烧录字幕时切 cwd 并使用相对 fontsdir 规避 Windows 中文路径坑。"""
    ff = ffmpeg_exe()
    video_abs = os.path.abspath(video_mp4)
    audio_abs = os.path.abspath(audio_wav)
    out_abs = os.path.abspath(out_mp4)
    os.makedirs(os.path.dirname(out_abs), exist_ok=True)
    dur_args = ["-t", f"{target_dur:.3f}"] if target_dur and target_dur > 0 else ["-shortest"]

    cwd = None
    if burn_subs and ass_path and os.path.exists(ass_path):
        ass_abs = os.path.abspath(ass_path)
        cwd = os.path.dirname(ass_abs)
        sub_filter = f"ass={os.path.basename(ass_abs)}"
        if fonts_dir and os.path.isdir(fonts_dir):
            rel_fonts = os.path.relpath(os.path.abspath(fonts_dir), cwd).replace("\\", "/")
            sub_filter += f":fontsdir={rel_fonts}"
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", video_abs, "-i", audio_abs,
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", sub_filter,
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", *dur_args, "-movflags", "+faststart",
            out_abs,
        ]
    elif burn_subs and srt_path and os.path.exists(srt_path):
        srt_abs = os.path.abspath(srt_path)
        cwd = os.path.dirname(srt_abs)
        font_name, _ = pick_subtitle_font()
        sub_filter = (
            f"subtitles={os.path.basename(srt_abs)}:"
            f"force_style='FontName={font_name},FontSize=20,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2,MarginV=24'"
        )
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", video_abs, "-i", audio_abs,
            "-map", "0:v:0", "-map", "1:a:0",
            "-vf", sub_filter,
            "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", *dur_args, "-movflags", "+faststart",
            out_abs,
        ]
    else:
        cmd = [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-i", video_abs, "-i", audio_abs,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", *dur_args, "-movflags", "+faststart",
            out_abs,
        ]
    subprocess.run(cmd, check=True, cwd=cwd)
    return out_abs


def _fmt_srt_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - math.floor(sec)) * 1000))
    if ms >= 1000:
        ms = 999
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - math.floor(sec)) * 100))
    if cs >= 100:
        cs = 99
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _compute_rms_envelope(wav_path: str, hop_sec: float = 0.01) -> Tuple[np.ndarray, float]:
    data, sr = sf.read(wav_path, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    hop = max(1, int(round(hop_sec * sr)))
    n_frames = len(data) // hop
    if n_frames <= 0:
        return np.zeros(0, dtype=np.float32), hop_sec
    rms = np.sqrt(np.mean(data[: n_frames * hop].reshape(n_frames, hop) ** 2, axis=1) + 1e-12)
    return rms, hop_sec


def _snap_boundaries_to_valleys(
    wav_path: str,
    lines: List[str],
    fallback_t0: float,
    fallback_t1: float,
    seg_start: float,
    window_sec: float = 0.45,
) -> List[Tuple[float, float, str]]:
    """按视觉音节数算出初始切分点，再吸附到实际 WAV 的 10ms 能量谷底（真实停顿气口）。"""
    weights = [max(0.5, visual_char_count(ln)) for ln in lines]
    total_w = sum(weights)

    rms, hop = _compute_rms_envelope(wav_path, hop_sec=0.01) if wav_path and os.path.exists(wav_path) else (np.zeros(0), 0.01)
    if len(rms) >= 10:
        active = np.where(rms > (10.0 ** (-42.0 / 20.0)))[0]
        if len(active) > 0:
            local_t0 = max(0.0, float(active[0]) * hop - 0.02)
            local_t1 = min(len(rms) * hop, float(active[-1] + 1) * hop + 0.06)
        else:
            local_t0 = max(0.0, fallback_t0 - seg_start)
            local_t1 = max(local_t0 + 0.4, fallback_t1 - seg_start)
    else:
        local_t0 = max(0.0, fallback_t0 - seg_start)
        local_t1 = max(local_t0 + 0.4, fallback_t1 - seg_start)

    cuts = [local_t0]
    acc = 0.0
    for w in weights[:-1]:
        acc += w
        est = local_t0 + (local_t1 - local_t0) * (acc / total_w)
        if len(rms) >= 10:
            lo = max(cuts[-1] + 0.35, est - window_sec)
            hi = min(local_t1 - 0.35, est + window_sec)
            i_lo = max(0, int(round(lo / hop)))
            i_hi = min(len(rms) - 1, int(round(hi / hop)))
            if i_hi > i_lo:
                est = (i_lo + int(np.argmin(rms[i_lo : i_hi + 1]))) * hop
        cuts.append(max(cuts[-1] + 0.35, min(local_t1 - 0.3, est)))
    cuts.append(max(cuts[-1] + 0.3, local_t1))

    return [(seg_start + cuts[i], seg_start + cuts[i + 1], lines[i]) for i in range(len(lines))]


def build_subtitle_entries(segments: List[Dict], max_chars: int = 18) -> List[Tuple[float, float, str]]:
    """生成带声学停顿吸附的统一字幕时间轴，供 SRT 与 ASS 共用。"""
    entries: List[Tuple[float, float, str]] = []
    for seg in segments:
        raw_text = (seg.get("raw_text") or "").strip()
        if not raw_text:
            continue
        lines = split_subtitle_lines(raw_text, max_chars=max_chars)
        if not lines:
            continue
        seg_start = float(seg["start"])
        seg_dur = float(seg.get("vo_dur") or 0.0)
        fallback_t0 = seg_start + float(seg.get("lead_pad", 0.12))
        fallback_t1 = max(fallback_t0 + 0.4, seg_start + seg_dur - float(seg.get("trail_pad", 0.28)))
        wav_path = seg.get("active_wav") or seg.get("wav") or ""
        entries.extend(_snap_boundaries_to_valleys(wav_path, lines, fallback_t0, fallback_t1, seg_start))
    return entries


def write_srt(segments: List[Dict], out_srt: str, max_chars: int = 18, entries: Optional[List[Tuple[float, float, str]]] = None) -> str:
    """导出标准 SRT 字幕（供剪映、B 站等软件编辑）。"""
    rows = entries if entries is not None else build_subtitle_entries(segments, max_chars=max_chars)
    os.makedirs(os.path.dirname(os.path.abspath(out_srt)), exist_ok=True)
    with open(out_srt, "w", encoding="utf-8") as f:
        for idx, (s, e, text) in enumerate(rows, 1):
            f.write(f"{idx}\n{_fmt_srt_time(s)} --> {_fmt_srt_time(e)}\n{text}\n\n")
    return out_srt


def write_ass(
    segments: List[Dict],
    out_ass: str,
    max_chars: int = 18,
    play_res_x: int = 1920,
    play_res_y: int = 1080,
    entries: Optional[List[Tuple[float, float, str]]] = None,
) -> Tuple[str, Optional[str]]:
    """按视频实际分辨率与系统自适应字体导出 ASS 中文字幕。返回 (ass_path, fonts_dir)。"""
    rows = entries if entries is not None else build_subtitle_entries(segments, max_chars=max_chars)
    font_name, fonts_dir = pick_subtitle_font()
    is_portrait = play_res_y > play_res_x
    font_size = max(24, int(round(play_res_x * 0.042))) if is_portrait else max(24, int(round(play_res_y * 0.0426)))
    margin_v = max(16, int(round(play_res_y * 0.06))) if is_portrait else max(14, int(round(play_res_y * 0.022)))
    margin_lr = max(28, int(round(play_res_x * 0.045)))
    outline = round(max(1.8, font_size * 0.06), 1)
    shadow = round(max(0.8, font_size * 0.022), 1)

    os.makedirs(os.path.dirname(os.path.abspath(out_ass)), exist_ok=True)
    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {play_res_x}\n"
        f"PlayResY: {play_res_y}\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{font_name},{font_size},&H00FFFFFF,&H000000FF,&H00181C24,&H64000000,"
        f"-1,0,0,0,100,100,1,0,1,{outline},{shadow},2,{margin_lr},{margin_lr},{margin_v},1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    with open(out_ass, "w", encoding="utf-8-sig") as f:
        f.write(header)
        for s, e, text in rows:
            safe_txt = text.replace("{", "(").replace("}", ")")
            f.write(f"Dialogue: 0,{_fmt_ass_time(s)},{_fmt_ass_time(e)},Default,,0,0,0,,{safe_txt}\n")
    return out_ass, fonts_dir


def measure_floor_db(wav_path: str) -> Dict[str, float]:
    """测量 20ms 帧底噪分位（p05/p10）与整体 RMS，用于拦截带房间混响的参考音/合成音。"""
    data, sr = sf.read(wav_path, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    hop = max(1, int(0.02 * sr))
    nf = len(data) // hop
    if nf < 5:
        return {"p05_db": -120.0, "p10_db": -120.0, "rms_db": -120.0, "dur": round(len(data) / max(sr, 1), 3)}
    fr = np.sqrt(np.mean(data[: nf * hop].reshape(nf, hop) ** 2, axis=1) + 1e-12)
    rms = float(np.sqrt(np.mean(data ** 2) + 1e-12))
    return {
        "p05_db": round(_dbfs(float(np.percentile(fr, 5))), 1),
        "p10_db": round(_dbfs(float(np.percentile(fr, 10))), 1),
        "rms_db": round(_dbfs(rms), 1),
        "dur": round(len(data) / sr, 3),
    }


def split_single_take_by_valleys(
    take_wav: str,
    spoken_texts: List[str],
    out_prefix: str,
    search_win: float = 1.25,
) -> Tuple[List[str], List[float], List[float]]:
    """按 80ms 平滑 RMS 停顿谷将整段连续录音切回多镜片段，选取最长静音段中点避免切字。"""
    data, sr = sf.read(take_wav, dtype="float32")
    if data.ndim > 1:
        data = data.mean(axis=1)
    hop = max(1, int(round(0.01 * sr)))
    nf = len(data) // hop
    rms = np.sqrt(np.mean(data[: nf * hop].reshape(nf, hop) ** 2, axis=1) + 1e-12)
    smooth = np.convolve(rms, np.ones(8, dtype=np.float32) / 8.0, mode="same")

    active = np.where(smooth > (10.0 ** (-42.0 / 20.0)))[0]
    t_start = max(0.0, float(active[0]) * 0.01 - 0.03) if len(active) else 0.0
    t_end = min(len(data) / sr, float(active[-1] + 1) * 0.01 + 0.06) if len(active) else len(data) / sr

    weights = [max(1.0, visual_char_count(t)) for t in spoken_texts]
    total_w = sum(weights)

    cuts = [t_start]
    valleys_db: List[float] = []
    acc = 0.0
    min_seg = max(0.6, min(1.8, (t_end - t_start) / (len(spoken_texts) * 2.5)))
    for w in weights[:-1]:
        acc += w
        est = t_start + (t_end - t_start) * (acc / total_w)
        lo = max(cuts[-1] + min_seg, est - search_win)
        hi = min(t_end - min_seg, est + search_win)
        i_lo = max(0, int(round(lo / 0.01)))
        i_hi = min(nf - 1, int(round(hi / 0.01)))
        if i_hi <= i_lo:
            cut_t = est
            v_db = -20.0
        else:
            seg = smooth[i_lo : i_hi + 1]
            v_min = float(np.min(seg))
            v_db = round(_dbfs(v_min), 1)
            thresh = max(v_min * 2.0, 10.0 ** (-38.0 / 20.0))
            quiet_idx = np.where(seg <= thresh)[0]
            if len(quiet_idx) > 0:
                runs: List[Tuple[int, int]] = []
                r0 = int(quiet_idx[0])
                prev = r0
                for q_raw in quiet_idx[1:]:
                    q = int(q_raw)
                    if q <= prev + 2:
                        prev = q
                    else:
                        runs.append((r0, prev))
                        r0 = q
                        prev = q
                runs.append((r0, prev))
                best_run = max(
                    runs,
                    key=lambda r: (r[1] - r[0], -float(np.mean(seg[r[0] : r[1] + 1]))),
                )
                cut_t = (i_lo + (best_run[0] + best_run[1]) / 2.0) * 0.01
                v_db = round(_dbfs(float(np.min(seg[best_run[0] : best_run[1] + 1]))), 1)
            else:
                cut_t = (i_lo + int(np.argmin(seg))) * 0.01
        cuts.append(cut_t)
        valleys_db.append(v_db)
    cuts.append(t_end)

    paths: List[str] = []
    for i in range(len(spoken_texts)):
        s0 = max(0, int(round(cuts[i] * sr)))
        s1 = min(len(data), int(round(cuts[i + 1] * sr)))
        out_p = f"{out_prefix}_{i + 1:02d}_raw.wav"
        os.makedirs(os.path.dirname(os.path.abspath(out_p)), exist_ok=True)
        sf.write(out_p, data[s0:s1], sr, subtype="PCM_16")
        paths.append(out_p)
    return paths, cuts, valleys_db
