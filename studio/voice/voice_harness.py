#!/usr/bin/env python3
"""voice-dub-harness 主控流水线（Breeze TTS 2 · 整段一条过 + 声学谷字幕对齐）。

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


def _file_sha256(path: str) -> str:
    if not path or not os.path.exists(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _voice_key(cfg: Dict[str, Any], seed: int, lead_pad: float, trail_pad: float) -> Dict[str, Any]:
    return {
        "provider": (cfg.get("provider") or "breeze").lower(),
        "speaker": cfg.get("speaker") or "explainer_gold",
        "quant": cfg.get("quant") or "q8_0",
        "cfgScale": float(cfg.get("cfgScale", 1.0)),
        "speed": float(cfg.get("speed") or 1.0),
        "refAudioSha": _file_sha256(cfg.get("refAudio") or ""),
        "refText": cfg.get("refText") or "",
        "instruction": cfg.get("instruction") or "",
        "device": cfg.get("device") or "auto",
        "seed": int(seed),
        "leadPad": lead_pad,
        "trailPad": trail_pad,
    }


def _sha256_obj(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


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
    return {"slug": slug, "title": title, "voice": {"provider": "breeze", "speaker": "explainer_gold"}, "beats": beats}


def _resolve_voice_cfg(
    doc: Dict[str, Any],
    provider_override: Optional[str] = None,
    speaker_override: Optional[str] = None,
    quant_override: Optional[str] = None,
    ref_audio_override: Optional[str] = None,
    ref_text_override: Optional[str] = None,
    instruction_override: Optional[str] = None,
    cfg_scale_override: Optional[float] = None,
    device_override: Optional[str] = None,
    per_beat: bool = False,
) -> Dict[str, Any]:
    raw_cfg = dict(doc.get("voice") or {})
    speaker = speaker_override or raw_cfg.get("speaker") or "explainer_gold"
    preset = None if (ref_audio_override or raw_cfg.get("refAudio")) else PR.load_preset(speaker)

    cfg: Dict[str, Any] = {}
    if preset and isinstance(preset.get("defaults"), dict):
        cfg.update(preset["defaults"])
    cfg.update(raw_cfg)

    if provider_override:
        cfg["provider"] = provider_override
    cfg["provider"] = (cfg.get("provider") or "breeze").lower()
    if preset:
        cfg["speaker"] = preset["id"]
    else:
        cfg["speaker"] = speaker
    if quant_override:
        cfg["quant"] = quant_override
    if ref_audio_override:
        cfg["refAudio"] = ref_audio_override
    if ref_text_override:
        cfg["refText"] = ref_text_override
    if instruction_override is not None:
        cfg["instruction"] = instruction_override
    if cfg_scale_override is not None:
        cfg["cfgScale"] = float(cfg_scale_override)
    if device_override:
        cfg["device"] = device_override
    if per_beat:
        cfg["singleTake"] = False

    cfg.setdefault("quant", "q8_0")
    cfg.setdefault("cfgScale", 1.0)
    cfg.setdefault("seed", 7)
    cfg.setdefault("singleTake", cfg["provider"] == "breeze")
    cfg.setdefault("leadPad", 0.08)
    cfg.setdefault("trailPad", 0.14)
    cfg.setdefault("padAfter", 0.24)
    cfg.setdefault("bgmGainDb", -9.5)
    cfg.setdefault("device", "auto")
    if cfg["provider"] == "mock":
        cfg["singleTake"] = False
    return cfg


def _write_review_md(
    out_md: str,
    title: str,
    slug: str,
    ver: str,
    cfg: Dict[str, Any],
    total_dur: float,
    records: List[Dict[str, Any]],
    outputs: Dict[str, str],
    synth_mode: str,
) -> None:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fails = sum(1 for r in records if r["qa"]["status"] == "FAIL")
    warns = sum(1 for r in records if r["qa"]["status"] == "WARN")
    cached = sum(1 for r in records if r.get("cached"))

    lines = [
        f"# 配音审听单 · {title}（`{slug}` / {ver}）",
        "",
        f"- **生成时间**：{now}",
        f"- **后端 / 音色 / 量化**：`{cfg.get('provider')}` / `{cfg.get('speaker')}` / `{cfg.get('quant')}` · `cfg={cfg.get('cfgScale')}` · `seed={cfg.get('seed')}`",
        f"- **合成策略**：`{synth_mode}`",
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
        "## 二、逐镜配音、底噪与声学质检明细",
        "",
        "| 镜序 | 起点 | 口播时长 | 槽位/镜长 | 变速 | 语速(字/s) | RMS | 底噪 `p05` | 重试 | 状态 | 发音清洗 / 诊断 |",
        "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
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
        floor_str = f"{r['p05_db']:.1f}dB" if r.get("p05_db") is not None else "-"
        lines.append(
            f"| {r['idx']:02d} | {r['start']:.2f}s | {r['vo_dur']:.2f}s | {r['beat_dur']:.2f}s | {tempo_str} | "
            f"{qa['chars_per_sec']:.2f} | {qa['rms_db']:.1f}dB | {floor_str} | {max(0, r['attempts']-1)} | **{qa['status']}** | {note_str} |"
        )

    lines += [
        "",
        "## 三、定性人工试听核对表（制作人多轮打磨）",
        "",
        "| 核对项 | 结论 (`PASS/FIX`) | 批注 |",
        "| :--- | :---: | :--- |",
        "| 1. 专业名词读音（缩写/公式/英文） | 待试听 | _若读错，写入 `studio/voice/pronunciation.json` 或剧本 `voice.pronunciation`_ |",
        "| 2. 停顿气口与句尾截断 | 待试听 | _确认 `leadPad/trailPad` 与停顿谷切分自然不切字_ |",
        "| 3. 情绪起伏与整体语速 | 待试听 | _默认 `explainer_gold` 约 4.4 字/s；可换 `seed` 或自定义 `refAudio`_ |",
        "| 4. 人声与背景音/拟音比例 | 待试听 | _默认 `bgmGainDb=-9.5` 闪避平滑不压人声_ |",
        "",
        "## 四、修改后增量重跑",
        "",
        "未改台词与音色参数时会自动命中 SHA-256 缓存秒过；改单句需单镜重跑时可加 `--per-beat`。",
        "",
    ]
    with open(out_md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def _synthesize_single_take(
    active_items: List[Tuple[int, Dict[str, Any], str, List[str]]],
    seg_dir: str,
    target_out_dir: str,
    voice_cfg: Dict[str, Any],
    base_seed: int,
    lead_pad: float,
    trail_pad: float,
    use_cache: bool,
    max_retries: int,
) -> Tuple[Dict[int, Dict[str, Any]], str]:
    spoken_list = [x[2] for x in active_items]
    full_spoken = "".join(spoken_list)
    take_wav = os.path.join(seg_dir, "_take_full.wav")
    take_meta_path = os.path.join(seg_dir, "_take_full.meta.json")
    take_hash = _sha256_obj({
        "texts": spoken_list,
        "voice": _voice_key(voice_cfg, base_seed, lead_pad, trail_pad),
    })

    take_cached = False
    if use_cache and os.path.isfile(take_wav) and os.path.isfile(take_meta_path):
        try:
            tm = json.load(open(take_meta_path, encoding="utf-8"))
            if tm.get("sha256") == take_hash:
                take_cached = True
        except Exception:
            pass

    if take_cached:
        print(f"  [TAKE] CACHE  {len(active_items)} 镜命中整段缓存")
        best_paths, _, _ = AQ.split_single_take_by_valleys(
            take_wav, spoken_list, os.path.join(seg_dir, "vo")
        )
        attempts = 1
        out_records: Dict[int, Dict[str, Any]] = {}
        for (idx, beat, spoken, replacements), raw_p in zip(active_items, best_paths):
            raw_vo = (beat.get("vo") or "").strip()
            wav_path = os.path.join(seg_dir, f"vo_{idx:02d}.wav")
            st = AQ.measure_floor_db(raw_p)
            AQ.trim_and_pad_wav(raw_p, wav_path, lead_pad=lead_pad, trail_pad=trail_pad)
            qa = AQ.inspect_audio(wav_path, raw_vo, lead_pad=lead_pad, trail_pad=trail_pad)
            out_records[idx] = {
                "idx": idx, "shot": beat.get("shot", ""), "raw_text": raw_vo,
                "spoken_text": spoken, "replacements": replacements,
                "wav": wav_path, "vo_dur": qa["dur_sec"], "sha256": take_hash,
                "attempts": attempts, "qa": qa, "cached": True,
                "p05_db": st["p05_db"], "lead_pad": lead_pad, "trail_pad": trail_pad,
            }
    else:
        best_bundle = None
        for attempt in range(1, max_retries + 2):
            seed_try = base_seed + (attempt - 1) * 101
            cand_take = os.path.join(seg_dir, f"_take_try{attempt}.wav")
            PR.synthesize_segment(full_spoken, cand_take, voice_cfg, seed=seed_try, split_chars=0)
            fl = AQ.measure_floor_db(cand_take)
            cand_prefix = os.path.join(seg_dir, f"_try{attempt}_vo")
            raw_paths, cuts, valleys = AQ.split_single_take_by_valleys(cand_take, spoken_list, cand_prefix)
            dry_ok = fl["p05_db"] <= -60.0
            valley_ok = all(v <= -32.0 for v in valleys)

            cand_records: Dict[int, Dict[str, Any]] = {}
            fails = 0
            for (idx, beat, spoken, replacements), raw_p in zip(active_items, raw_paths):
                raw_vo = (beat.get("vo") or "").strip()
                t_wav = f"{cand_prefix}_{idx:02d}_trim.wav"
                st = AQ.measure_floor_db(raw_p)
                AQ.trim_and_pad_wav(raw_p, t_wav, lead_pad=lead_pad, trail_pad=trail_pad)
                qa = AQ.inspect_audio(t_wav, raw_vo, lead_pad=lead_pad, trail_pad=trail_pad)
                if qa["status"] == "FAIL":
                    fails += 1
                cand_records[idx] = {
                    "idx": idx, "shot": beat.get("shot", ""), "raw_text": raw_vo,
                    "spoken_text": spoken, "replacements": replacements,
                    "tmp_wav": t_wav, "vo_dur": qa["dur_sec"], "sha256": take_hash,
                    "attempts": attempt, "qa": qa, "cached": False,
                    "p05_db": st["p05_db"], "lead_pad": lead_pad, "trail_pad": trail_pad,
                }

            score = (
                1 if fails == 0 else 0,
                1 if dry_ok else 0,
                1 if valley_ok else 0,
                -fl["p05_db"],
                -max(valleys) if valleys else 120.0,
            )
            print(
                f"  [TAKE] SYNTH#{attempt} seed={seed_try}  {fl['dur']:.2f}s  "
                f"p05={fl['p05_db']:.1f}dB  valleys={[round(v, 1) for v in valleys]}  FAIL={fails}"
            )
            if best_bundle is None or score > best_bundle["score"]:
                best_bundle = {
                    "score": score, "take_wav": cand_take, "floor": fl,
                    "cuts": cuts, "valleys": valleys, "seed": seed_try, "records": cand_records,
                }
            if fails == 0 and dry_ok and valley_ok:
                break

        shutil.copy2(best_bundle["take_wav"], take_wav)
        with open(take_meta_path, "w", encoding="utf-8") as mf:
            json.dump({
                "sha256": take_hash, "seed": best_bundle["seed"],
                "floor": best_bundle["floor"], "cuts": [round(c, 3) for c in best_bundle["cuts"]],
                "valleys_db": best_bundle["valleys"],
            }, mf, ensure_ascii=False, indent=2)

        out_records = {}
        for idx, rec in best_bundle["records"].items():
            wav_path = os.path.join(seg_dir, f"vo_{idx:02d}.wav")
            shutil.copy2(rec.pop("tmp_wav"), wav_path)
            rec["wav"] = wav_path
            out_records[idx] = rec

        for fn in os.listdir(seg_dir):
            if fn.startswith("_take_try") or fn.startswith("_try"):
                try:
                    os.remove(os.path.join(seg_dir, fn))
                except OSError:
                    pass

    take_mp3 = os.path.join(target_out_dir, "take_full_raw.mp3")
    AQ.export_mp3(take_wav, take_mp3)
    return out_records, take_mp3


def run_pipeline(
    script_path: Optional[str] = None,
    inline_text: Optional[str] = None,
    provider_override: Optional[str] = None,
    speaker_override: Optional[str] = None,
    quant_override: Optional[str] = None,
    ref_audio_override: Optional[str] = None,
    ref_text_override: Optional[str] = None,
    instruction_override: Optional[str] = None,
    cfg_scale_override: Optional[float] = None,
    device_override: Optional[str] = None,
    per_beat: bool = False,
    ver: str = "v1",
    use_cache: bool = True,
    max_retries: int = 2,
    mode: str = "auto",
    bgm_path: Optional[str] = None,
    bgm_gain_db: Optional[float] = None,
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

    voice_cfg = _resolve_voice_cfg(
        doc,
        provider_override=provider_override,
        speaker_override=speaker_override,
        quant_override=quant_override,
        ref_audio_override=ref_audio_override,
        ref_text_override=ref_text_override,
        instruction_override=instruction_override,
        cfg_scale_override=cfg_scale_override,
        device_override=device_override,
        per_beat=per_beat,
    )
    custom_dict = voice_cfg.get("pronunciation") or {}
    lead_pad = float(voice_cfg["leadPad"])
    trail_pad = float(voice_cfg["trailPad"])
    pad_after = float(voice_cfg["padAfter"])
    base_seed = int(voice_cfg["seed"])
    eff_bgm_gain = float(bgm_gain_db if bgm_gain_db is not None else voice_cfg["bgmGainDb"])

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

    active_items: List[Tuple[int, Dict[str, Any], str, List[str]]] = []
    for i, beat in enumerate(beats):
        raw_vo = (beat.get("vo") or "").strip()
        if raw_vo:
            spoken, replacements = NM.normalize_vo_text(raw_vo, custom_dict=custom_dict)
            active_items.append((i + 1, beat, spoken, replacements))

    use_single_take = bool(voice_cfg.get("singleTake")) and voice_cfg["provider"] == "breeze" and len(active_items) >= 2
    synth_mode = "single-take" if use_single_take else "per-beat"
    print(
        f"=== 配音 Harness: {title} ({len(beats)} 镜 / mode={eff_mode} / "
        f"synth={synth_mode} / provider={voice_cfg['provider']} / speaker={voice_cfg['speaker']} / ver={ver}) ==="
    )

    records: List[Dict[str, Any]] = []
    take_mp3 = ""
    try:
        active_map: Dict[int, Dict[str, Any]] = {}
        if use_single_take:
            active_map, take_mp3 = _synthesize_single_take(
                active_items, seg_dir, target_out_dir, voice_cfg,
                base_seed, lead_pad, trail_pad, use_cache, max_retries,
            )
        else:
            for idx, beat, spoken_text, replacements in active_items:
                raw_vo = (beat.get("vo") or "").strip()
                wav_path = os.path.join(seg_dir, f"vo_{idx:02d}.wav")
                meta_path = os.path.join(seg_dir, f"vo_{idx:02d}.meta.json")
                raw_tmp = os.path.join(seg_dir, f"_raw_{idx:02d}.wav")
                cur_hash = _sha256_obj({
                    "spoken": spoken_text,
                    "voice": _voice_key(voice_cfg, base_seed, lead_pad, trail_pad),
                })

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
                    best_info = None
                    while attempts <= max_retries:
                        attempts += 1
                        seed_try = base_seed + (attempts - 1) * 101
                        PR.synthesize_segment(spoken_text, raw_tmp, voice_cfg, seed=seed_try)
                        st = AQ.measure_floor_db(raw_tmp)
                        AQ.trim_and_pad_wav(raw_tmp, wav_path, lead_pad=lead_pad, trail_pad=trail_pad)
                        qa = AQ.inspect_audio(wav_path, raw_vo, lead_pad=lead_pad, trail_pad=trail_pad)
                        best_info = {
                            "idx": idx, "shot": beat.get("shot", ""), "raw_text": raw_vo,
                            "spoken_text": spoken_text, "replacements": replacements,
                            "wav": wav_path, "vo_dur": qa["dur_sec"], "sha256": cur_hash,
                            "attempts": attempts, "qa": qa, "cached": False,
                            "p05_db": st["p05_db"], "lead_pad": lead_pad, "trail_pad": trail_pad,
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
                        f"  [{idx:02d}] SYNTH  {rec['vo_dur']:.2f}s  {rec['qa']['chars_per_sec']:.2f}字/s  "
                        f"{rec['qa']['status']}  {raw_vo[:24]}"
                    )
                active_map[idx] = rec

        for i, beat in enumerate(beats):
            idx = i + 1
            if idx in active_map:
                records.append(active_map[idx])
            else:
                records.append({
                    "idx": idx, "shot": beat.get("shot", ""), "raw_text": "", "spoken_text": "",
                    "replacements": [], "wav": "", "vo_dur": 0.0,
                    "beat_dur": float(beat.get("dur") or 4.0), "cached": True, "attempts": 0,
                    "p05_db": None,
                    "qa": {"status": "SKIP", "reasons": ["无 vo 文案"], "dur_sec": 0.0,
                           "speech_dur_sec": 0.0, "rms_db": -99.0, "peak_db": -99.0,
                           "chars": 0.0, "chars_per_sec": 0.0, "max_internal_gap_sec": 0.0},
                    "lead_pad": lead_pad, "trail_pad": trail_pad,
                })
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
                max_vo = max(0.4, slot_dur - 0.12)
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
        json.dump(
            {"slug": slug, "ver": ver, "mode": eff_mode, "synth_mode": synth_mode, "total_dur": total_dur, "segments": records},
            f, ensure_ascii=False, indent=2,
        )

    synced_json_path = os.path.join(target_out_dir, f"{slug}_synced.json")
    with open(synced_json_path, "w", encoding="utf-8") as f:
        json.dump(synced_doc, f, ensure_ascii=False, indent=2)

    vo_master = os.path.join(target_out_dir, "vo_master.wav")
    master_segs = [{"wav": r.get("active_wav") or r["wav"], "start": r["start"]} for r in records if r["wav"]]
    AQ.build_vo_master(master_segs, total_dur, vo_master, normalize_lufs=True)
    vo_mp3 = os.path.join(target_out_dir, "vo_master.mp3")
    AQ.export_mp3(vo_master, vo_mp3)

    default_max_chars = 14 if res_y > res_x else 16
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
            AQ.mix_with_bgm_ducking(vo_master, bgm_source, mix_master, total_dur, bgm_gain_db=eff_bgm_gain)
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
        "整段原声一条过 MP3": take_mp3,
        "版本快照": ver_vo,
        "自动闪避混音轨": mix_master or "",
        "同步字幕 SRT": srt_path,
        "硬字幕样式 ASS": ass_path,
        "以音定画剧本 JSON": synced_json_path,
        "时间轴明细": timeline_path,
    }
    review_md = os.path.join(target_out_dir, "review_vo.md")
    _write_review_md(review_md, title, slug, ver, voice_cfg, total_dur, records, outputs, synth_mode)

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
    ap = argparse.ArgumentParser(description="Breeze TTS 2 视频配音 Harness（整段一条过 + 声学谷字幕 + 增量缓存）")
    ap.add_argument("script", nargs="?", default=None, help="剧本路径（.json 或纯文本 .txt）")
    ap.add_argument("--text", default=None, help="直接传入台词文本（无需单独建文件）")
    ap.add_argument("--provider", default=None, choices=["breeze", "mock"])
    ap.add_argument("--speaker", default=None, help="预设音色（默认 explainer_gold）")
    ap.add_argument("--quant", default=None, choices=["q8_0", "q4_k"], help="Breeze TTS 2 量化档位")
    ap.add_argument("--ref-audio", default=None, help="自定义参考干声 WAV（覆盖默认预设）")
    ap.add_argument("--ref-text", default=None, help="自定义参考干声的精确文字稿")
    ap.add_argument("--instruction", default=None, help="可选风格指令（Voice Design / Voice Direction）")
    ap.add_argument("--cfg-scale", type=float, default=None, help="引导强度（纯克隆推荐 1.0）")
    ap.add_argument("--device", default=None, choices=["auto", "te-cpu", "cpu"], help="推理设备")
    ap.add_argument("--per-beat", action="store_true", help="禁用整段一条过，改为逐镜独立合成")
    ap.add_argument("--ver", default="v1")
    ap.add_argument("--mode", default="auto", choices=["auto", "fit-video", "audio-first"])
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--max-retries", type=int, default=2)
    ap.add_argument("--bgm", default=None, help="可选外部背景音乐 WAV/MP3，自动开启闪避")
    ap.add_argument("--bgm-gain-db", type=float, default=None)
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
        quant_override=a.quant,
        ref_audio_override=a.ref_audio,
        ref_text_override=a.ref_text,
        instruction_override=a.instruction,
        cfg_scale_override=a.cfg_scale,
        device_override=a.device,
        per_beat=a.per_beat,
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
