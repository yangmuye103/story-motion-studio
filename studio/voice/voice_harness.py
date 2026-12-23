#!/usr/bin/env python3
"""voice-dub-harness 主控流水线（story-motion-studio 跨平台整合版）。

支持两种模式：
  1. audio-first（无 --video 或被 compose_v3.py 调用）：先配音、实测时长反算 beat.dur
  2. fit-video（传入 --video）：按视频时长拟合时间槽、无变调压缩、保留原音轨并自动闪避、声学谷吸附烧录字幕
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import sys
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import audio_qa as AQ  # noqa: E402
import normalize as NM  # noqa: E402
import providers as PR  # noqa: E402

SPEAKER_ALIASES = {
    "男声": "zh-CN-YunxiNeural",
    "沉稳": "zh-CN-YunxiNeural",
    "女声": "zh-CN-XiaoxiaoNeural",
    "知性": "zh-CN-XiaoxiaoNeural",
    "解说": "zh-CN-YunjianNeural",
    "新闻": "zh-CN-YunjianNeural",
    "温暖女声": "zh-CN-XiaoyiNeural",
}


def _file_sha256(path: str) -> str:
    if not path or not os.path.exists(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _seg_hash(spoken_text: str, cfg: Dict[str, Any], seed: int, lead_pad: float, trail_pad: float) -> str:
    key_obj = {
        "spoken": spoken_text,
        "provider": (cfg.get("provider") or "edge").lower(),
        "speaker": cfg.get("speaker") or "",
        "modelId": cfg.get("modelId") or "",
        "speed": float(cfg.get("speed") or 1.0),
        "rate": cfg.get("rate") or "",
        "pitch": cfg.get("pitch") or "",
        "refAudioSha": _file_sha256(cfg.get("refAudio") or ""),
        "instruct": cfg.get("instruct") or "",
        "seed": int(seed),
        "leadPad": lead_pad,
        "trailPad": trail_pad,
    }
    return hashlib.sha256(json.dumps(key_obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _parse_time_val(s: str) -> float:
    s = s.strip()
    if ":" in s:
        parts = s.split(":")
        return float(parts[0]) * 60.0 + float(parts[1])
    return float(s)


def _slugify(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]+", "_", raw).strip("_") or "dub_project"


def load_script_doc(script_path: Optional[str], inline_text: Optional[str] = None) -> Dict[str, Any]:
    """统一加载 JSON 剧本、纯文本 .txt 台词或命令行直传 --text。"""
    if script_path:
        if not os.path.exists(script_path):
            raise SystemExit(f"找不到剧本文件: {script_path}")
        if script_path.lower().endswith(".json"):
            with open(script_path, encoding="utf-8") as f:
                return json.load(f)
        with open(script_path, encoding="utf-8") as f:
            lines = f.read().splitlines()
        slug = _slugify(os.path.splitext(os.path.basename(script_path))[0])
        title = os.path.splitext(os.path.basename(script_path))[0]
    elif inline_text:
        lines = [s.strip() for s in re.split(r"[\r\n]+|(?<=[。！？!?])", inline_text) if s.strip()]
        slug = "quick_dub"
        title = "快速台词配音"
    else:
        raise SystemExit("请提供剧本文件（.json / .txt）或 --text 台词")

    beats: List[Dict[str, Any]] = []
    time_re = re.compile(r"^\s*\[?\s*(\d+(?::\d+)?(?:\.\d+)?)\s*[-–~～]\s*(\d+(?::\d+)?(?:\.\d+)?)\s*\]?\s*(.+)$")
    for ln in lines:
        raw = ln.strip()
        if not raw or raw.startswith("#"):
            continue
        m = time_re.match(raw)
        if m:
            t0, t1, txt = _parse_time_val(m.group(1)), _parse_time_val(m.group(2)), m.group(3).strip()
            beats.append({"shot": f"line_{len(beats)+1:02d}", "start": round(t0, 3), "dur": round(max(0.5, t1 - t0), 3), "vo": txt})
        else:
            beats.append({"shot": f"line_{len(beats)+1:02d}", "vo": raw})
    return {"slug": slug, "title": title, "voice": {"provider": "edge", "speed": 1.05}, "beats": beats}


def _write_review_md(
    out_md: str,
    title: str,
    slug: str,
    ver: str,
    cfg: Dict[str, Any],
    total_dur: float,
    records: List[Dict[str, Any]],
    outputs: Dict[str, str],
) -> None:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fails = sum(1 for r in records if r["qa"]["status"] == "FAIL")
    warns = sum(1 for r in records if r["qa"]["status"] == "WARN")
    cached = sum(1 for r in records if r.get("cached"))

    lines = [
        f"# 配音审听单 · {title}（`{slug}` / {ver}）",
        "",
        f"- **生成时间**：{now}",
        f"- **后端 / 音色**：`{cfg.get('provider')}` / `{cfg.get('speaker') or 'default'}` · `speed={cfg.get('speed', 1.0)}`",
        f"- **总时长**：{total_dur:.2f}s（{len(records)} 镜，命中缓存 {cached} 镜）",
        f"- **声学质检统计**：`FAIL={fails}` / `WARN={warns}`",
        "",
        "## 一、产出文件",
        "",
    ]
    for k, p in outputs.items():
        if p:
            lines.append(f"- **{k}**：`{p}`")

    lines += [
        "",
        "## 二、逐镜配音、发音替换与声学质检明细",
        "",
        "| 镜序 | 起点 | 口播时长 | 槽位/镜长 | 变速 | 语速(字/s) | RMS | 重试 | 状态 | 发音清洗 / 诊断 |",
        "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for r in records:
        qa = r["qa"]
        notes = []
        if r.get("cached"):
            notes.append("CACHE")
        if r["replacements"]:
            notes.append("词典: " + ", ".join(r["replacements"]))
        if qa["reasons"]:
            notes.append(" / ".join(qa["reasons"]))
        note_str = "；".join(notes) if notes else "自然清晰"
        tempo_str = f"{r.get('tempo', 1.0):.2f}×" if r.get("tempo", 1.0) > 1.005 else "1.00×"
        lines.append(
            f"| {r['idx']:02d} | {r['start']:.2f}s | {r['vo_dur']:.2f}s | {r['beat_dur']:.2f}s | {tempo_str} | "
            f"{qa['chars_per_sec']:.2f} | {qa['rms_db']:.1f}dB | {r['attempts']-1} | **{qa['status']}** | {note_str} |"
        )

    lines += [
        "",
        "## 三、定性人工试听核对表（制作人多轮打磨）",
        "",
        "| 核对项 | 结论 (`PASS/FIX`) | 批注 |",
        "| :--- | :---: | :--- |",
        "| 1. 专业名词读音（缩写/公式/英文） | 待试听 | _若读错，写入 `studio/voice/pronunciation.json` 或剧本 `voice.pronunciation`_ |",
        "| 2. 停顿气口与句尾截断 | 待试听 | _确认 `leadPad/trailPad` 呼吸自然不抢拍_ |",
        "| 3. 情绪起伏与整体节奏 | 待试听 | _可调整 `speed`、`speaker` 或切换 `qwen3_tts` 克隆音色_ |",
        "| 4. 人声与背景音/拟音比例 | 待试听 | _如有 BGM/Foley，确认闪避平滑不压人声_ |",
        "",
        "## 四、修改后增量重跑",
        "",
        "未改台词的镜头会自动命中 SHA-256 缓存秒过，仅重渲改动镜头。",
        "",
    ]
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def run_pipeline(
    script_path: Optional[str] = None,
    inline_text: Optional[str] = None,
    provider_override: Optional[str] = None,
    speaker_override: Optional[str] = None,
    ver: str = "v1",
    use_cache: bool = True,
    max_retries: int = 2,
    mode: str = "auto",
    bgm_path: Optional[str] = None,
    bgm_gain_db: float = -8.0,
    video_path: Optional[str] = None,
    burn_subs: bool = False,
    mute_video: bool = False,
    out_dir: Optional[str] = None,
    play_res: Tuple[int, int] = (1920, 1080),
) -> Dict[str, Any]:
    doc = load_script_doc(script_path, inline_text=inline_text)

    slug = doc.get("slug") or "dub_project"
    title = doc.get("title") or slug
    beats = doc.get("beats") or []
    if not beats:
        raise SystemExit("剧本 beats 为空")

    voice_cfg = dict(doc.get("voice") or {})
    if provider_override:
        voice_cfg["provider"] = provider_override
    if speaker_override:
        voice_cfg["speaker"] = SPEAKER_ALIASES.get(speaker_override, speaker_override)
    elif voice_cfg.get("speaker") in SPEAKER_ALIASES:
        voice_cfg["speaker"] = SPEAKER_ALIASES[voice_cfg["speaker"]]
    voice_cfg.setdefault("provider", "edge")
    voice_cfg.setdefault("speed", 1.0)
    custom_dict = voice_cfg.get("pronunciation") or {}
    lead_pad = float(voice_cfg.get("leadPad", 0.12))
    trail_pad = float(voice_cfg.get("trailPad", 0.24))
    pad_after = float(voice_cfg.get("padAfter", 0.28))
    base_seed = int(voice_cfg.get("seed", 42))

    eff_mode = ("fit-video" if video_path else "audio-first") if mode == "auto" else mode
    video_info = {"dur": 0.0, "has_audio": False, "width": play_res[0], "height": play_res[1]}
    if video_path:
        if not os.path.exists(video_path):
            raise SystemExit(f"找不到视频文件: {video_path}")
        video_info = AQ.probe_media(video_path)

    res_x, res_y = int(video_info["width"]), int(video_info["height"])
    target_out_dir = out_dir or os.path.join(STUDIO, "out", f"vo_{slug}")
    seg_dir = os.path.join(target_out_dir, "segments")
    os.makedirs(seg_dir, exist_ok=True)

    print(f"=== 配音 Harness: {title} ({len(beats)} 镜 / mode={eff_mode} / provider={voice_cfg['provider']} / ver={ver}) ===")
    records: List[Dict[str, Any]] = []

    try:
        for i, beat in enumerate(beats):
            idx = i + 1
            raw_vo = (beat.get("vo") or "").strip()
            if not raw_vo:
                records.append({
                    "idx": idx, "shot": beat.get("shot", ""), "raw_text": "", "spoken_text": "",
                    "replacements": [], "wav": "", "vo_dur": 0.0,
                    "beat_dur": float(beat.get("dur") or 4.0), "cached": True, "attempts": 0,
                    "qa": {"status": "SKIP", "reasons": ["无 vo 文案"], "dur_sec": 0.0,
                           "speech_dur_sec": 0.0, "rms_db": -99.0, "peak_db": -99.0,
                           "chars": 0.0, "chars_per_sec": 0.0, "max_internal_gap_sec": 0.0},
                    "lead_pad": lead_pad, "trail_pad": trail_pad,
                })
                continue

            spoken_text, replacements = NM.normalize_vo_text(raw_vo, custom_dict=custom_dict)
            wav_path = os.path.join(seg_dir, f"vo_{idx:02d}.wav")
            meta_path = os.path.join(seg_dir, f"vo_{idx:02d}.meta.json")
            raw_tmp = os.path.join(seg_dir, f"_raw_{idx:02d}.wav")
            cur_hash = _seg_hash(spoken_text, voice_cfg, base_seed, lead_pad, trail_pad)

            cached_hit = False
            meta = None
            if use_cache and os.path.exists(wav_path) and os.path.exists(meta_path):
                try:
                    m = json.load(open(meta_path, encoding="utf-8"))
                    if m.get("sha256") == cur_hash:
                        cached_hit = True
                        meta = m
                except Exception:
                    pass

            if cached_hit and meta:
                print(f"  [{idx:02d}] CACHE  {meta['vo_dur']:.2f}s  {meta['qa']['status']}  {raw_vo[:24]}")
                rec = dict(meta)
                rec["cached"] = True
            else:
                attempts = 0
                best_qa = None
                best_info = None
                while attempts <= max_retries:
                    attempts += 1
                    seed_try = base_seed + (attempts - 1) * 101
                    PR.synthesize_segment(spoken_text, raw_tmp, voice_cfg, seed=seed_try)
                    AQ.trim_and_pad_wav(raw_tmp, wav_path, lead_pad=lead_pad, trail_pad=trail_pad)
                    qa = AQ.inspect_audio(wav_path, raw_vo, lead_pad=lead_pad, trail_pad=trail_pad)
                    best_qa = qa
                    best_info = {
                        "idx": idx, "shot": beat.get("shot", ""), "raw_text": raw_vo,
                        "spoken_text": spoken_text, "replacements": replacements,
                        "wav": wav_path, "vo_dur": qa["dur_sec"], "sha256": cur_hash,
                        "attempts": attempts, "qa": qa, "cached": False,
                        "lead_pad": lead_pad, "trail_pad": trail_pad,
                    }
                    if qa["status"] != "FAIL":
                        break
                    print(f"  [{idx:02d}] RETRY#{attempts} 声学质检未过: {', '.join(qa['reasons'])}")

                if os.path.exists(raw_tmp):
                    os.remove(raw_tmp)
                rec = best_info
                with open(meta_path, "w", encoding="utf-8") as mf:
                    json.dump(rec, mf, ensure_ascii=False, indent=2)
                print(
                    f"  [{idx:02d}] SYNTH  {rec['vo_dur']:.2f}s  {best_qa['chars_per_sec']:.2f}字/s  "
                    f"{best_qa['status']}  {raw_vo[:24]}"
                )

            records.append(rec)
    finally:
        PR.release_gpu()

    synced_doc = json.loads(json.dumps(doc))
    if eff_mode == "fit-video" and video_info["dur"] > 0:
        video_dur = float(video_info["dur"])
        has_explicit_dur = all(b.get("dur") is not None for b in beats)
        if has_explicit_dur:
            raw_durs = [max(0.5, float(b["dur"])) for b in beats]
            scale = video_dur / sum(raw_durs)
            slot_durs = [round(d * scale, 3) for d in raw_durs]
            slot_durs[-1] = round(max(0.5, video_dur - sum(slot_durs[:-1])), 3)
        else:
            weights = [max(1.0, NM.visual_char_count(b.get("vo") or "")) for b in beats]
            total_w = sum(weights)
            slot_durs = [round(video_dur * (w / total_w), 3) for w in weights]
            slot_durs[-1] = round(max(0.5, video_dur - sum(slot_durs[:-1])), 3)

        cur_t = 0.0
        for i, rec in enumerate(records):
            beat = synced_doc["beats"][i]
            slot_start = float(beat["start"]) if (beat.get("start") is not None and has_explicit_dur) else cur_t
            slot_dur = slot_durs[i]
            rec["start"] = round(slot_start, 3)
            rec["beat_dur"] = round(slot_dur, 3)
            beat["dur"] = rec["beat_dur"]
            rec["tempo"] = 1.0
            if rec["wav"] and rec["vo_dur"] > 0:
                max_vo = max(0.4, slot_dur - 0.14)
                fit_wav = os.path.join(seg_dir, f"fit_{rec['idx']:02d}.wav")
                new_dur, tempo = AQ.fit_wav_to_slot(rec["wav"], fit_wav, max_vo)
                rec["active_wav"] = fit_wav
                rec["vo_dur"] = new_dur
                rec["tempo"] = tempo
                if tempo > 1.25:
                    if rec["qa"]["status"] == "PASS":
                        rec["qa"]["status"] = "WARN"
                    rec["qa"]["reasons"].append(f"为贴合镜长已加速{tempo:.2f}×，建议精简台词")
                    print(f"  [{rec['idx']:02d}] FIT    {new_dur:.2f}s / {slot_dur:.2f}s  ({tempo:.2f}× WARN)")
                elif tempo > 1.005:
                    print(f"  [{rec['idx']:02d}] FIT    {new_dur:.2f}s / {slot_dur:.2f}s  ({tempo:.2f}×)")
            cur_t = slot_start + slot_dur
        total_dur = round(video_dur, 3)
    else:
        cur_t = 0.0
        for i, rec in enumerate(records):
            beat = synced_doc["beats"][i]
            orig_dur = float(beat.get("dur") or 3.5)
            if rec["vo_dur"] > 0:
                new_dur = round(
                    max(orig_dur, rec["vo_dur"] + pad_after) if doc.get("lockMinDur", True) else max(2.2, rec["vo_dur"] + pad_after),
                    2,
                )
            else:
                new_dur = orig_dur
            beat["dur"] = new_dur
            rec["start"] = round(cur_t, 3)
            rec["beat_dur"] = new_dur
            rec["active_wav"] = rec["wav"]
            rec["tempo"] = 1.0
            cur_t += new_dur
        total_dur = round(cur_t, 3)

    timeline_path = os.path.join(target_out_dir, "timeline.json")
    with open(timeline_path, "w", encoding="utf-8") as f:
        json.dump({"slug": slug, "ver": ver, "mode": eff_mode, "total_dur": total_dur, "segments": records}, f, ensure_ascii=False, indent=2)

    synced_json_path = os.path.join(target_out_dir, f"{slug}_synced.json")
    with open(synced_json_path, "w", encoding="utf-8") as f:
        json.dump(synced_doc, f, ensure_ascii=False, indent=2)

    vo_master = os.path.join(target_out_dir, "vo_master.wav")
    master_segs = [{"wav": r.get("active_wav") or r["wav"], "start": r["start"]} for r in records if r["wav"]]
    AQ.build_vo_master(master_segs, total_dur, vo_master, normalize_lufs=True)
    vo_mp3 = os.path.join(target_out_dir, "vo_master.mp3")
    AQ.export_mp3(vo_master, vo_mp3)

    default_max_chars = 14 if res_y > res_x else 18
    max_sub_chars = int(voice_cfg.get("maxSubChars", default_max_chars))
    sub_segs = [r for r in records if r["raw_text"]]
    sub_entries = AQ.build_subtitle_entries(sub_segs, max_chars=max_sub_chars)
    srt_path = os.path.join(target_out_dir, "subtitles.srt")
    AQ.write_srt(sub_segs, srt_path, max_chars=max_sub_chars, entries=sub_entries)
    ass_path = os.path.join(target_out_dir, "subtitles.ass")
    _, fonts_dir = AQ.write_ass(
        sub_segs, ass_path, max_chars=max_sub_chars, play_res_x=res_x, play_res_y=res_y, entries=sub_entries
    )

    mix_master = None
    tmp_orig_audio = None
    try:
        bgm_source = bgm_path if (bgm_path and os.path.exists(bgm_path)) else None
        if not bgm_source and video_path and not mute_video and video_info["has_audio"]:
            tmp_orig_audio = os.path.join(PR.CACHE_DIR, "tmp", f"{slug}_orig_audio.wav")
            AQ.extract_video_audio(video_path, tmp_orig_audio)
            bgm_source = tmp_orig_audio
            print("  [MIX]  已抽取原视频音轨，开启 sidechaincompress 自动闪避保留拟音")
        if bgm_source:
            mix_master = os.path.join(target_out_dir, "mix_master.wav")
            AQ.mix_with_bgm_ducking(vo_master, bgm_source, mix_master, total_dur, bgm_gain_db=bgm_gain_db)
    finally:
        if tmp_orig_audio and os.path.exists(tmp_orig_audio):
            try:
                os.remove(tmp_orig_audio)
            except OSError:
                pass

    dubbed_mp4 = None
    if video_path and os.path.exists(video_path):
        dubbed_mp4 = os.path.join(target_out_dir, f"dubbed_{slug}_{ver}.mp4")
        target_dur = video_info["dur"] if eff_mode == "fit-video" and video_info["dur"] > 0 else None
        AQ.mux_video_with_audio(
            video_path, mix_master or vo_master, dubbed_mp4,
            srt_path=srt_path, ass_path=ass_path, burn_subs=burn_subs,
            target_dur=target_dur, fonts_dir=fonts_dir,
        )

    ver_vo = os.path.join(target_out_dir, f"vo_master_{ver}.wav")
    shutil.copy2(vo_master, ver_vo)
    ver_mp3 = os.path.join(target_out_dir, f"vo_master_{ver}.mp3")
    shutil.copy2(vo_mp3, ver_mp3)
    if mix_master:
        shutil.copy2(mix_master, os.path.join(target_out_dir, f"mix_master_{ver}.wav"))

    outputs = {
        "合成视频 MP4": dubbed_mp4 or "",
        "人声总轨 (-16 LUFS)": vo_master,
        "通用试听 MP3 (192k)": vo_mp3,
        "版本快照": ver_vo,
        "自动闪避混音轨": mix_master or "",
        "同步字幕 SRT": srt_path,
        "硬字幕样式 ASS": ass_path,
        "以音定画剧本 JSON": synced_json_path,
        "时间轴明细": timeline_path,
    }
    review_md = os.path.join(target_out_dir, "review_vo.md")
    _write_review_md(review_md, title, slug, ver, voice_cfg, total_dur, records, outputs)

    fails = sum(1 for r in records if r["qa"]["status"] == "FAIL")
    warns = sum(1 for r in records if r["qa"]["status"] == "WARN")
    print(f"DONE  {vo_master}  (total={total_dur:.2f}s / FAIL={fails}, WARN={warns})")
    print(f"MP3   {vo_mp3}")
    if mix_master:
        print(f"MIX   {mix_master}")
    if dubbed_mp4:
        print(f"VIDEO {dubbed_mp4}")
    print(f"SRT   {srt_path}")
    print(f"ASS   {ass_path}")
    print(f"REVIEW {review_md}")
    return {
        "out_dir": target_out_dir,
        "total_dur": total_dur,
        "fails": fails,
        "warns": warns,
        "vo_master": vo_master,
        "vo_mp3": vo_mp3,
        "mix_master": mix_master,
        "srt_path": srt_path,
        "ass_path": ass_path,
        "fonts_dir": fonts_dir,
        "synced_json": synced_json_path,
        "synced_doc": synced_doc,
        "timeline_path": timeline_path,
        "review_md": review_md,
        "video": dubbed_mp4,
    }


def main():
    ap = argparse.ArgumentParser(description="AI 视频配音 Harness（双模式对齐 + 跨平台声学谷字幕 + 增量缓存）")
    ap.add_argument("script", nargs="?", default=None, help="剧本路径（.json 或纯文本 .txt）")
    ap.add_argument("--text", default=None, help="直接传入台词文本（无需单独建文件）")
    ap.add_argument("--provider", default=None, choices=["edge", "kokoro", "qwen3_tts", "openai_compat", "mock"])
    ap.add_argument("--speaker", default=None, help="音色 ID 或中文别名（男声/女声/解说/温暖女声）")
    ap.add_argument("--ver", default="v1")
    ap.add_argument("--mode", default="auto", choices=["auto", "fit-video", "audio-first"])
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--max-retries", type=int, default=2)
    ap.add_argument("--bgm", default=None, help="可选外部背景音乐 WAV/MP3，自动开启闪避")
    ap.add_argument("--bgm-gain-db", type=float, default=-8.0)
    ap.add_argument("--video", default=None, help="可选待配音视频 MP4")
    ap.add_argument("--burn-subs", action="store_true", help="封装视频时硬烧录 ASS 中文字幕")
    ap.add_argument("--mute-video", action="store_true", help="不保留原视频音轨")
    ap.add_argument("--out-dir", default=None, help="自定义输出目录")
    a = ap.parse_args()
    res = run_pipeline(
        a.script,
        inline_text=a.text,
        provider_override=a.provider,
        speaker_override=a.speaker,
        ver=a.ver,
        use_cache=not a.no_cache,
        max_retries=a.max_retries,
        mode=a.mode,
        bgm_path=a.bgm,
        bgm_gain_db=a.bgm_gain_db,
        video_path=a.video,
        burn_subs=a.burn_subs,
        mute_video=a.mute_video,
        out_dir=a.out_dir,
    )
    sys.exit(1 if res["fails"] > 0 else 0)


if __name__ == "__main__":
    main()
