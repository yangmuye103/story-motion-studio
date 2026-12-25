#!/usr/bin/env python3
"""Breeze TTS 2（Breeze-TTS-2.cpp Vulkan/CPU）与 Mock 测试后端适配器。

所有后端输出统一标准化为 24000 Hz / mono / PCM 16-bit WAV；
运行时与模型严格收拢至 <REPO>/models/breeze-tts/，预设母带位于 studio/voice/presets/。

支持后端：
  - breeze : 官方 Breeze TTS 2 权重经 Breeze-TTS-2.cpp (GGUF Q8_0/Q4_K) 本地推理，
             内置 explainer_gold 256 KB 锁定母带（支持 .breeze 快速缓存与 .wav 跨版本回退）
  - mock   : 纯 NumPy 确定性测试语音（离线/CI 冒烟用）
"""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from typing import Any, Dict, Optional, Tuple

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))      # studio/voice
STUDIO = os.path.dirname(HERE)                          # studio
REPO = os.path.dirname(STUDIO)                          # repo root
CACHE_DIR = os.path.join(REPO, ".cache")
MODELS_DIR = os.path.join(REPO, "models")
PRESETS_DIR = os.path.join(HERE, "presets")
BREEZE_DIR = os.path.join(MODELS_DIR, "breeze-tts")
TARGET_SR = 24000

BREEZE_RELEASE_TAG = "v0.1.7"
BREEZE_BIN_URLS = {
    ("windows", "amd64"): f"https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/{BREEZE_RELEASE_TAG}/breeze-tts-2-{BREEZE_RELEASE_TAG}-windows-x64-vulkan.zip",
    ("windows", "x86_64"): f"https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/{BREEZE_RELEASE_TAG}/breeze-tts-2-{BREEZE_RELEASE_TAG}-windows-x64-vulkan.zip",
    ("linux", "x86_64"): f"https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/{BREEZE_RELEASE_TAG}/breeze-tts-2-{BREEZE_RELEASE_TAG}-linux-x64-vulkan.tar.gz",
    ("linux", "amd64"): f"https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/{BREEZE_RELEASE_TAG}/breeze-tts-2-{BREEZE_RELEASE_TAG}-linux-x64-vulkan.tar.gz",
}
BREEZE_MODEL_URLS = {
    "q8_0": "https://huggingface.co/HoppouAI/Breeze-TTS-2.cpp/resolve/main/breeze-tts-2-q8_0.gguf",
    "q4_k": "https://huggingface.co/HoppouAI/Breeze-TTS-2.cpp/resolve/main/breeze-tts-2-q4_k.gguf",
}
BREEZE_MODEL_MIN_BYTES = {
    "q8_0": 3_400_000_000,
    "q4_k": 2_300_000_000,
}

PRESET_ALIASES = {
    "": "explainer_gold",
    "default": "explainer_gold",
    "默认": "explainer_gold",
    "女声": "explainer_gold",
    "科普女声": "explainer_gold",
    "解说": "explainer_gold",
    "explainer_gold": "explainer_gold",
}


def ffmpeg_exe() -> str:
    for key in ("VOICE_FFMPEG", "MG_FFMPEG"):
        env_ff = os.environ.get(key)
        if env_ff and os.path.exists(env_ff):
            return env_ff
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def release_gpu() -> None:
    """Breeze-TTS-2.cpp 为独立子进程，退出即自动释放全部显存。"""
    return


def load_preset(name_or_alias: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """加载内置音色预设；返回包含解析后绝对路径的字典，未匹配时返回 None。"""
    key = (name_or_alias or "").strip()
    preset_id = PRESET_ALIASES.get(key.lower(), PRESET_ALIASES.get(key, key))
    preset_dir = os.path.join(PRESETS_DIR, preset_id)
    meta_path = os.path.join(preset_dir, "preset.json")
    if not os.path.isfile(meta_path):
        return None
    with open(meta_path, encoding="utf-8") as f:
        data = json.load(f)
    data["dir"] = preset_dir
    data["wav_path"] = os.path.join(preset_dir, data["wav"]) if data.get("wav") else ""
    data["breeze_path"] = os.path.join(preset_dir, data["breeze"]) if data.get("breeze") else ""
    return data


def _find_breeze_cli(bin_root: str) -> Optional[str]:
    exe_name = "breeze-cli.exe" if sys.platform == "win32" else "breeze-cli"
    if not os.path.isdir(bin_root):
        return None
    for root, _, files in os.walk(bin_root):
        if exe_name in files:
            return os.path.join(root, exe_name)
    return None


def _download_with_resume(url: str, dest: str, min_bytes: int = 0) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    curl = shutil.which("curl") or shutil.which("curl.exe")
    if curl:
        for attempt in range(1, 6):
            r = subprocess.run(
                [curl, "-L", "--fail", "--http1.1", "--retry", "5", "--retry-delay", "3", "-C", "-", "-o", dest, url],
                check=False,
            )
            if r.returncode == 0 and os.path.isfile(dest) and os.path.getsize(dest) >= min_bytes:
                return
            print(f"  [WARN] 下载中断 (curl exit {r.returncode}, 第 {attempt}/5 次)，正在断点续传...", flush=True)
        raise RuntimeError(f"下载失败（已重试 5 次）: {url}")

    # 无 curl 时回退 Python 标准库分块断点续传
    for attempt in range(1, 6):
        existing = os.path.getsize(dest) if os.path.isfile(dest) else 0
        req = urllib.request.Request(url, headers={"User-Agent": "story-motion-studio"})
        if existing > 0:
            req.add_header("Range", f"bytes={existing}-")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                mode = "ab" if (existing > 0 and resp.status == 206) else "wb"
                with open(dest, mode) as out:
                    while True:
                        chunk = resp.read(1024 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
            if os.path.isfile(dest) and os.path.getsize(dest) >= min_bytes:
                return
        except Exception as e:
            print(f"  [WARN] 下载中断 ({e}, 第 {attempt}/5 次)，正在续传...", flush=True)
    raise RuntimeError(f"下载失败（已重试 5 次）: {url}")


def ensure_breeze_runtime(quant: str = "q8_0", auto_download: bool = True) -> Tuple[str, str]:
    """定位或自动下载预编译 Breeze-TTS-2.cpp 运行时与量化 GGUF 模型。"""
    quant = (quant or "q8_0").lower()
    if quant not in BREEZE_MODEL_URLS:
        raise ValueError(f"不支持的量化档位: {quant!r}（可选: q8_0 / q4_k）")

    # 1. CLI 可执行文件
    cli_path = os.environ.get("BREEZE_CLI")
    if cli_path and os.path.isfile(cli_path):
        resolved_cli = cli_path
    else:
        bin_dir = os.path.join(BREEZE_DIR, "bin")
        resolved_cli = _find_breeze_cli(bin_dir)
        if not resolved_cli:
            if not auto_download:
                raise FileNotFoundError(
                    f"未找到 breeze-cli（可设环境变量 BREEZE_CLI 或运行 python studio/voice/providers.py --setup）"
                )
            sys_key = (platform.system().lower(), platform.machine().lower())
            url = BREEZE_BIN_URLS.get(sys_key)
            if not url:
                raise RuntimeError(
                    f"当前平台 {sys_key} 暂无预编译二进制；请从 https://github.com/HoppouAI/Breeze-TTS-2.cpp 编译后设置环境变量 BREEZE_CLI。"
                )
            os.makedirs(bin_dir, exist_ok=True)
            archive = os.path.join(bin_dir, os.path.basename(url))
            print(f"-> 首次使用，正在下载 Breeze-TTS-2.cpp ({BREEZE_RELEASE_TAG}, ~70 MB)...", flush=True)
            _download_with_resume(url, archive, min_bytes=10_000_000)
            if archive.endswith(".zip"):
                with zipfile.ZipFile(archive, "r") as zf:
                    zf.extractall(bin_dir)
            else:
                with tarfile.open(archive, "r:gz") as tf:
                    tf.extractall(bin_dir)
            os.remove(archive)
            resolved_cli = _find_breeze_cli(bin_dir)
            if not resolved_cli:
                raise RuntimeError(f"解压后未找到 breeze-cli: {bin_dir}")
            if sys.platform != "win32":
                os.chmod(resolved_cli, 0o755)

    # 2. GGUF 权重
    model_env = os.environ.get("BREEZE_MODEL")
    if model_env and os.path.isfile(model_env):
        resolved_model = model_env
    else:
        model_dir = os.path.join(BREEZE_DIR, "models")
        resolved_model = os.path.join(model_dir, f"breeze-tts-2-{quant}.gguf")
        min_bytes = BREEZE_MODEL_MIN_BYTES[quant]
        if not (os.path.isfile(resolved_model) and os.path.getsize(resolved_model) >= min_bytes):
            if not auto_download:
                raise FileNotFoundError(
                    f"未找到 Breeze TTS 2 模型: {resolved_model}（可设 BREEZE_MODEL 或运行 python studio/voice/providers.py --setup --quant {quant}）"
                )
            url = BREEZE_MODEL_URLS[quant]
            size_hint = "3.32 GB" if quant == "q8_0" else "2.4 GB"
            print(f"-> 首次使用，正在下载 breeze-tts-2-{quant}.gguf ({size_hint}，支持断点续传)...", flush=True)
            _download_with_resume(url, resolved_model, min_bytes=min_bytes)

    return resolved_cli, resolved_model


def _normalize_to_24k_mono(in_wav: str, out_wav: str) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", in_wav,
        "-ar", str(TARGET_SR), "-ac", "1", "-c:a", "pcm_s16le",
        out_wav,
    ]
    subprocess.run(cmd, check=True)


def _run_breeze_cli(cmd_base: list, device: str) -> subprocess.CompletedProcess:
    device = (device or "auto").lower()
    extra = []
    if device == "te-cpu":
        extra = ["--te-cpu"]
    elif device == "cpu":
        extra = ["--cpu"]

    r = subprocess.run(cmd_base + extra, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0 and device == "auto":
        err = (r.stderr or "") + (r.stdout or "")
        if any(k in err.lower() for k in ("out of memory", "oom", "alloc", "vulkan", "device")):
            print("  [WARN] Vulkan 显存不足或初始化失败，自动回退 --te-cpu 重试...", flush=True)
            r = subprocess.run(cmd_base + ["--te-cpu"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r


def _synth_breeze(text: str, out_wav: str, cfg: Dict[str, Any], seed: int, split_chars: Optional[int] = None) -> Dict[str, Any]:
    quant = (cfg.get("quant") or "q8_0").lower()
    device = (cfg.get("device") or "auto").lower()
    cfg_scale = float(cfg.get("cfgScale", 1.0))
    max_new = int(cfg.get("maxNew", 600))
    cli, model = ensure_breeze_runtime(quant=quant, auto_download=bool(cfg.get("autoDownload", True)))

    ref_audio = (cfg.get("refAudio") or "").strip()
    ref_text = (cfg.get("refText") or "").strip()
    instruction = (cfg.get("instruction") or "").strip()
    speaker = (cfg.get("speaker") or "explainer_gold").strip()

    preset = None if ref_audio else load_preset(speaker)
    if preset and not instruction and not cfg.get("forceVoiceDesign"):
        use_preset = True
    else:
        use_preset = False

    with tempfile.TemporaryDirectory(prefix="breeze_") as td:
        raw_out = os.path.join(td, "out.wav")
        base_tail = ["--text", text, "--cfg-scale", f"{cfg_scale}", "--seed", str(int(seed)), "--max-new", str(max_new), "--output", raw_out]
        if split_chars is not None:
            base_tail += ["--split-chars", str(int(split_chars))]
        if instruction:
            base_tail += ["--instruction", instruction]

        if use_preset and preset:
            breeze_ok = os.path.isfile(preset["breeze_path"])
            if breeze_ok:
                cmd = [cli, model, "--voice", preset["id"], "--voices-dir", preset["dir"]] + base_tail
                r = _run_breeze_cli(cmd, device)
                if r.returncode != 0 and os.path.isfile(preset["wav_path"]):
                    print("  [WARN] .breeze 缓存与当前码本不兼容，自动回退母带 WAV 重新编码...", flush=True)
                    breeze_ok = False
            if not breeze_ok:
                if not os.path.isfile(preset["wav_path"]):
                    raise FileNotFoundError(f"缺少预设母带 WAV: {preset['wav_path']}")
                cmd = [cli, model, "--ref-audio", preset["wav_path"], "--ref-text", preset["refText"]] + base_tail
                r = _run_breeze_cli(cmd, device)
            voice_label = preset["id"]
        elif ref_audio:
            if not os.path.isfile(ref_audio):
                raise FileNotFoundError(f"找不到参考音频: {ref_audio}")
            if not ref_text:
                raise ValueError("使用自定义 refAudio 时必须同时提供 refText（参考音频精确文本）")
            cmd = [cli, model, "--ref-audio", ref_audio, "--ref-text", ref_text] + base_tail
            r = _run_breeze_cli(cmd, device)
            voice_label = os.path.basename(ref_audio)
        else:
            cmd = [cli, model] + base_tail
            r = _run_breeze_cli(cmd, device)
            voice_label = "voice_design"

        if r.returncode != 0 or not os.path.isfile(raw_out):
            msg = (r.stderr or r.stdout or "unknown error").strip()
            raise RuntimeError(f"Breeze TTS 2 合成失败 (exit {r.returncode}): {msg[-800:]}")

        _normalize_to_24k_mono(raw_out, out_wav)

    return {"provider": "breeze", "speaker": voice_label, "quant": quant, "cfgScale": cfg_scale, "seed": int(seed)}


def _synth_mock(text: str, out_wav: str, cfg: Dict[str, Any], seed: int) -> Dict[str, Any]:
    """纯 NumPy 确定性测试语音（仅用于离线/CI 冒烟）。"""
    rng = np.random.default_rng(int(seed))
    eff_len = max(2, len("".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff" or ch.isalnum())))
    speed = float(cfg.get("speed") or 1.0)
    dur = max(0.9, eff_len / (4.4 * max(0.5, speed)))
    n = int(round(dur * TARGET_SR))
    t = np.arange(n, dtype=np.float32) / TARGET_SR

    f0 = 210.0 + 18.0 * np.sin(2.0 * np.pi * 1.4 * t + float(rng.uniform(0, 6.28)))
    sig = 0.22 * np.sin(2.0 * np.pi * np.cumsum(f0) / TARGET_SR) + 0.08 * np.sin(4.0 * np.pi * np.cumsum(f0) / TARGET_SR)
    syll_hz = 4.4 * max(0.5, speed)
    env = 0.5 + 0.5 * np.sin(2.0 * np.pi * syll_hz * t)
    env = np.clip(env ** 0.7, 0.08, 1.0)
    fade = min(n // 8, int(0.06 * TARGET_SR))
    if fade > 1:
        env[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
        env[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    pcm = np.clip(sig * env, -0.9, 0.9)
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    sf.write(out_wav, pcm, TARGET_SR, subtype="PCM_16")
    return {"provider": "mock", "speaker": "mock", "seed": int(seed)}


def synthesize_segment(
    text: str,
    out_wav: str,
    cfg: Dict[str, Any],
    seed: int = 7,
    split_chars: Optional[int] = None,
) -> Dict[str, Any]:
    provider = (cfg.get("provider") or "breeze").lower()
    if provider == "breeze":
        return _synth_breeze(text, out_wav, cfg, seed, split_chars=split_chars)
    if provider == "mock":
        return _synth_mock(text, out_wav, cfg, seed)
    raise ValueError(f"未知 TTS 后端: {provider!r}（可选: breeze / mock）")


def main() -> None:
    ap = argparse.ArgumentParser(description="Breeze TTS 2 运行时与模型管理工具")
    ap.add_argument("--setup", action="store_true", help="预下载 Breeze-TTS-2.cpp 二进制与量化 GGUF 模型")
    ap.add_argument("--quant", default="q8_0", choices=["q8_0", "q4_k"], help="模型量化档位（默认 q8_0）")
    a = ap.parse_args()
    if a.setup:
        cli, model = ensure_breeze_runtime(quant=a.quant, auto_download=True)
        print(f"OK CLI:   {cli}")
        print(f"OK MODEL: {model}")
        return
    preset = load_preset("explainer_gold")
    print("Preset:", preset["id"] if preset else "missing")
    print("Bin dir:", os.path.join(BREEZE_DIR, "bin"))
    print("Model dir:", os.path.join(BREEZE_DIR, "models"))


if __name__ == "__main__":
    main()
