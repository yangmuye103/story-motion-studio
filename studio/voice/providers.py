#!/usr/bin/env python3
"""可插拔多后端 AI 配音适配器（story-motion-studio 跨平台整合版）。
所有后端输出统一标准化为 24000 Hz / mono / PCM 16-bit WAV；
缓存收拢至 <REPO>/.cache/，模型收拢至 <REPO>/models/。

支持后端：
  - edge          : 微软神经语音（在线零显存，内置 3 次指数退避重试）
  - kokoro        : Kokoro-82M-v1.1-zh（ONNX 100% 离线开源，纯 CPU/低显存）
  - qwen3_tts     : Qwen3-TTS-12Hz-0.6B（针对 6GB Turing 卡强制 float16，支持克隆与显存释放）
  - openai_compat : 任意 OpenAI 兼容 /v1/audio/speech 服务
  - mock          : 纯 NumPy 确定性测试音（离线/CI 冒烟用）
"""
import asyncio
import gc
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

import numpy as np
import soundfile as sf

HERE = os.path.dirname(os.path.abspath(__file__))      # studio/voice
STUDIO = os.path.dirname(HERE)                          # studio
REPO = os.path.dirname(STUDIO)                          # repo root
CACHE_DIR = os.path.join(REPO, ".cache")
MODELS_DIR = os.path.join(REPO, "models")
TARGET_SR = 24000

os.environ.setdefault("HF_HOME", os.path.join(CACHE_DIR, "hf"))
os.environ.setdefault("TORCH_HOME", os.path.join(CACHE_DIR, "torch"))

_QWEN_CACHE: Dict[str, Any] = {"model": None, "model_id": None}
_KOKORO_CACHE: Dict[str, Any] = {"engine": None, "g2p": None}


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


def convert_to_standard_wav(src_audio: str, dst_wav: str, sr: int = TARGET_SR) -> None:
    """用 ffmpeg 将任意音频统一转为 24kHz 单声道 PCM 16-bit WAV。"""
    os.makedirs(os.path.dirname(os.path.abspath(dst_wav)), exist_ok=True)
    cmd = [
        ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", src_audio,
        "-ac", "1", "-ar", str(sr), "-c:a", "pcm_s16le",
        dst_wav,
    ]
    subprocess.run(cmd, check=True)


def release_gpu() -> None:
    """显式卸载 Qwen3-TTS GPU 模型并清空 CUDA 缓存。"""
    if _QWEN_CACHE["model"] is not None:
        _QWEN_CACHE["model"] = None
        _QWEN_CACHE["model_id"] = None
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def _speed_to_edge_rate(speed: float) -> str:
    pct = int(round((float(speed) - 1.0) * 100))
    pct = max(-50, min(80, pct))
    return f"{pct:+d}%"


def _synth_edge(text: str, out_wav: str, cfg: Dict[str, Any], seed: int) -> Dict[str, Any]:
    import edge_tts

    speaker = cfg.get("speaker") or "zh-CN-YunxiNeural"
    speed = float(cfg.get("speed") or 1.0)
    rate = cfg.get("rate") or _speed_to_edge_rate(speed)
    pitch = cfg.get("pitch") or "+0Hz"

    tmp_dir = os.path.join(CACHE_DIR, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    fd, tmp_mp3 = tempfile.mkstemp(suffix=".mp3", dir=tmp_dir)
    os.close(fd)

    async def _run():
        comm = edge_tts.Communicate(text=text, voice=speaker, rate=rate, pitch=pitch)
        await comm.save(tmp_mp3)

    last_err: Optional[Exception] = None
    try:
        for attempt in range(3):
            try:
                asyncio.run(_run())
                last_err = None
                break
            except Exception as e:
                last_err = e
                if attempt < 2:
                    delay = 1.5 * (2 ** attempt)
                    print(f"    [edge] 连接波动 ({type(e).__name__})，{delay:.1f}s 后重试 ({attempt+2}/3)...")
                    time.sleep(delay)
        if last_err is not None:
            raise last_err
        convert_to_standard_wav(tmp_mp3, out_wav)
    finally:
        if os.path.exists(tmp_mp3):
            try:
                os.remove(tmp_mp3)
            except OSError:
                pass
    return {"provider": "edge", "speaker": speaker, "rate": rate, "seed": seed}


def _synth_kokoro(text: str, out_wav: str, cfg: Dict[str, Any], seed: int) -> Dict[str, Any]:
    from kokoro_onnx import Kokoro
    from misaki import zh

    model_dir = cfg.get("modelDir") or os.path.join(MODELS_DIR, "kokoro-v1.1-zh")
    onnx_p = os.path.join(model_dir, "kokoro-v1.1-zh.onnx")
    voices_p = os.path.join(model_dir, "voices-v1.1-zh.bin")
    cfg_p = os.path.join(model_dir, "config.json")
    for p in (onnx_p, voices_p, cfg_p):
        if not os.path.exists(p):
            raise FileNotFoundError(
                f"缺少 Kokoro 离线模型文件: {p}\n"
                f"请将 kokoro-v1.1-zh.onnx / voices-v1.1-zh.bin / config.json 放入 {model_dir}"
            )

    if _KOKORO_CACHE["engine"] is None:
        _KOKORO_CACHE["g2p"] = zh.ZHG2P(version="1.1")
        _KOKORO_CACHE["engine"] = Kokoro(model_path=onnx_p, voices_path=voices_p, vocab_config=cfg_p)

    speaker = cfg.get("speaker") or "zf_001"
    speed = float(cfg.get("speed") or 1.0)
    phonemes, _ = _KOKORO_CACHE["g2p"](text)
    samples, sr = _KOKORO_CACHE["engine"].create(phonemes, voice=speaker, speed=speed, is_phonemes=True)

    tmp_dir = os.path.join(CACHE_DIR, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    fd, tmp_wav = tempfile.mkstemp(suffix=".wav", dir=tmp_dir)
    os.close(fd)
    try:
        sf.write(tmp_wav, samples, sr)
        convert_to_standard_wav(tmp_wav, out_wav)
    finally:
        if os.path.exists(tmp_wav):
            os.remove(tmp_wav)
    return {"provider": "kokoro", "speaker": speaker, "speed": speed, "seed": seed}


def _synth_qwen3_tts(text: str, out_wav: str, cfg: Dict[str, Any], seed: int) -> Dict[str, Any]:
    base_url = cfg.get("baseUrl")
    if base_url:
        return _synth_openai_compat(text, out_wav, cfg, seed, provider_label="qwen3_tts_http")

    import torch
    from qwen_tts import Qwen3TTSModel

    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    ref_audio = cfg.get("refAudio")
    ref_text = cfg.get("refText") or ""
    default_id = "Qwen/Qwen3-TTS-12Hz-0.6B-Base" if ref_audio else "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice"
    model_id = cfg.get("modelId") or default_id

    # 6GB Turing 卡无原生 bfloat16，强制 float16 防报错与 OOM
    if _QWEN_CACHE["model"] is None or _QWEN_CACHE["model_id"] != model_id:
        release_gpu()
        dtype = torch.float16 if torch.cuda.is_available() else torch.float32
        _QWEN_CACHE["model"] = Qwen3TTSModel.from_pretrained(
            model_id,
            torch_dtype=dtype,
            device_map="cuda:0" if torch.cuda.is_available() else "cpu",
        )
        _QWEN_CACHE["model_id"] = model_id

    tts = _QWEN_CACHE["model"]
    lang = cfg.get("language") or "chinese"

    if ref_audio:
        prompt = tts.create_voice_clone_prompt(ref_audio=ref_audio, ref_text=ref_text)
        wavs, sr = tts.generate_voice_clone(
            text=text, language=lang, voice_clone_prompt=prompt, non_streaming_mode=True
        )
    else:
        speaker = cfg.get("speaker") or "Vivian"
        instruct = cfg.get("instruct") or ""
        wavs, sr = tts.generate_custom_voice(
            text=text, language=lang, speaker=speaker, instruct=instruct or None
        )

    tmp_dir = os.path.join(CACHE_DIR, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    fd, tmp_wav = tempfile.mkstemp(suffix=".wav", dir=tmp_dir)
    os.close(fd)
    try:
        sf.write(tmp_wav, wavs[0], sr)
        convert_to_standard_wav(tmp_wav, out_wav)
    finally:
        if os.path.exists(tmp_wav):
            os.remove(tmp_wav)
    return {"provider": "qwen3_tts", "modelId": model_id, "speaker": cfg.get("speaker") or "clone", "seed": seed}


def _synth_openai_compat(
    text: str, out_wav: str, cfg: Dict[str, Any], seed: int, provider_label: str = "openai_compat"
) -> Dict[str, Any]:
    base_url = (cfg.get("baseUrl") or os.environ.get("TTS_BASE_URL") or "").rstrip("/")
    if not base_url:
        raise ValueError("openai_compat 后端需要配置 voice.baseUrl 或环境变量 TTS_BASE_URL")
    endpoint = base_url if base_url.endswith("/audio/speech") else f"{base_url}/v1/audio/speech"
    api_key = os.environ.get(cfg.get("apiKeyEnv") or "TTS_API_KEY", "")
    model = cfg.get("modelId") or "tts-1"
    speaker = cfg.get("speaker") or "alloy"
    speed = float(cfg.get("speed") or 1.0)

    payload = json.dumps({
        "model": model,
        "input": text,
        "voice": speaker,
        "speed": speed,
        "response_format": "wav",
    }).encode("utf-8")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
    tmp_dir = os.path.join(CACHE_DIR, "tmp")
    os.makedirs(tmp_dir, exist_ok=True)
    fd, tmp_bin = tempfile.mkstemp(suffix=".audio", dir=tmp_dir)
    os.close(fd)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = resp.read()
        with open(tmp_bin, "wb") as f:
            f.write(data)
        convert_to_standard_wav(tmp_bin, out_wav)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")[:300]
        raise RuntimeError(f"TTS HTTP {e.code}: {body}") from e
    finally:
        if os.path.exists(tmp_bin):
            os.remove(tmp_bin)
    return {"provider": provider_label, "endpoint": endpoint, "speaker": speaker, "seed": seed}


def _synth_mock(text: str, out_wav: str, cfg: Dict[str, Any], seed: int) -> Dict[str, Any]:
    """确定性离线测试语音（按字数模拟 4.2 字/秒的语音包络，便于无网冒烟测试）。"""
    from normalize import visual_char_count

    speed = max(0.5, float(cfg.get("speed") or 1.0))
    n_chars = max(4.0, visual_char_count(text))
    dur = max(0.8, n_chars / (4.2 * speed))
    sr = TARGET_SR
    n_samples = int(round(dur * sr))
    t = np.arange(n_samples, dtype=np.float32) / sr
    rng = np.random.default_rng(seed)

    f0 = 150.0 + 18.0 * np.sin(2.0 * np.pi * 1.4 * t + rng.uniform(0, 6.28))
    phase = 2.0 * np.pi * np.cumsum(f0) / sr
    wave = 0.22 * np.sin(phase) + 0.11 * np.sin(2.0 * phase) + 0.05 * np.sin(3.0 * phase)

    syll_rate = 4.2 * speed
    env = 0.55 + 0.45 * np.clip(np.sin(np.pi * t * syll_rate) ** 2, 0.0, 1.0)
    fade = min(int(0.08 * sr), n_samples // 6)
    if fade > 0:
        env[:fade] *= np.linspace(0, 1, fade)
        env[-fade:] *= np.linspace(1, 0, fade)

    pcm = np.clip(wave * env, -0.95, 0.95).astype(np.float32)
    os.makedirs(os.path.dirname(os.path.abspath(out_wav)), exist_ok=True)
    sf.write(out_wav, pcm, sr, subtype="PCM_16")
    return {"provider": "mock", "speaker": "mock-voice", "speed": speed, "seed": seed}


def synthesize_segment(text: str, out_wav: str, cfg: Optional[Dict[str, Any]] = None, seed: int = 42) -> Dict[str, Any]:
    cfg = cfg or {}
    provider = (cfg.get("provider") or "edge").lower()
    if provider == "edge":
        return _synth_edge(text, out_wav, cfg, seed)
    if provider == "kokoro":
        return _synth_kokoro(text, out_wav, cfg, seed)
    if provider == "qwen3_tts":
        return _synth_qwen3_tts(text, out_wav, cfg, seed)
    if provider == "openai_compat":
        return _synth_openai_compat(text, out_wav, cfg, seed)
    if provider == "mock":
        return _synth_mock(text, out_wav, cfg, seed)
    raise ValueError(f"未知 TTS 后端: {provider!r}（可选: edge / kokoro / qwen3_tts / openai_compat / mock）")
