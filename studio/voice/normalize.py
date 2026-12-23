#!/usr/bin/env python3
"""口播文本发音清洗与有效朗读字数估算模块。"""
import json
import os
import re
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DICT_PATH = os.path.join(HERE, "pronunciation.json")


def load_pronunciation_dict(dict_path: Optional[str] = None, custom_dict: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    path = dict_path or DEFAULT_DICT_PATH
    base: Dict[str, str] = {}
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            base = json.load(f)
    if custom_dict:
        base.update(custom_dict)
    return base


def _is_ascii_word(s: str) -> bool:
    return bool(re.match(r"^[A-Za-z0-9_.+-]+$", s))


def normalize_vo_text(
    text: str,
    custom_dict: Optional[Dict[str, str]] = None,
    dict_path: Optional[str] = None,
) -> Tuple[str, List[str]]:
    """清洗口播文本并应用发音词典，返回 (朗读文本, 替换日志列表)。"""
    raw = re.sub(r"<[^>]+>", "", str(text or "")).strip()
    raw = re.sub(r"\s+", " ", raw)
    # 去掉装饰性符号（保留正常标点）
    raw = raw.replace("·", "，").replace("→", "到").replace("↔", "和")
    replacements: List[str] = []

    pdict = load_pronunciation_dict(dict_path=dict_path, custom_dict=custom_dict)
    # 单次占位替换，防止短词二次命中长词已替换出的英文片段（如 1080p 再次匹配 1080P）
    spoken = raw
    tokens: Dict[str, str] = {}
    for idx_k, k in enumerate(sorted(pdict.keys(), key=len, reverse=True)):
        val = str(pdict[k])
        if _is_ascii_word(k):
            pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(k)}(?![A-Za-z0-9])", re.IGNORECASE)
        else:
            pat = re.compile(re.escape(k))
        placeholder = f"\x00P{idx_k}\x00"
        new_spoken, n = pat.subn(placeholder, spoken)
        if n > 0:
            tokens[placeholder] = val
            replacements.append(f"{k}→{val}(×{n})")
            spoken = new_spoken
    for placeholder, val in tokens.items():
        spoken = spoken.replace(placeholder, val)

    # 规则化常见数字与符号表达
    def _rep_range(m):
        replacements.append(f"{m.group(0)}→{m.group(1)}到{m.group(2)}")
        return f"{m.group(1)}到{m.group(2)}"

    spoken = re.sub(r"(\d+(?:\.\d+)?)\s*[–—~～-]\s*(\d+(?:\.\d+)?)", _rep_range, spoken)

    def _rep_approx_pct(m):
        out = f"约百分之{m.group(1)}"
        replacements.append(f"{m.group(0)}→{out}")
        return out

    spoken = re.sub(r"[~≈]\s*(\d+(?:\.\d+)?)\s*%", _rep_approx_pct, spoken)

    def _rep_pct(m):
        out = f"百分之{m.group(1)}"
        replacements.append(f"{m.group(0)}→{out}")
        return out

    spoken = re.sub(r"(\d+(?:\.\d+)?)\s*%", _rep_pct, spoken)

    def _rep_mult(m):
        out = f"{m.group(1)}倍"
        replacements.append(f"{m.group(0)}→{out}")
        return out

    spoken = re.sub(r"(\d+(?:\.\d+)?)\s*[×xX](?![A-Za-z0-9])", _rep_mult, spoken)
    spoken = re.sub(r"\s{2,}", " ", spoken).strip()
    return spoken, replacements


def visual_char_count(text: str) -> float:
    """估算口播有效朗读音节数：汉字计 1.0，数字串计 1.2，英文词计 1.2。"""
    s = re.sub(r"<[^>]+>", "", str(text or ""))
    s = re.sub(r"[，。！？、；：（）()\[\]【】\"'“”‘’—–,.!?;:\s]+", " ", s).strip()
    if not s:
        return 0.0
    cjk = len(re.findall(r"[\u4e00-\u9fff]", s))
    en_words = len(re.findall(r"[A-Za-z]+", s))
    nums = len(re.findall(r"\d+(?:\.\d+)?", s))
    return round(cjk * 1.0 + en_words * 1.15 + nums * 1.2, 2)


def _sub_visual_width(s: str) -> float:
    return sum(0.55 if ord(ch) < 128 else 1.0 for ch in s)


def split_subtitle_lines(text: str, max_chars: int = 18) -> List[str]:
    """按自然标点与视觉宽度切分字幕行，不把英文词或数字串从中间截断。"""
    clean = re.sub(r"<[^>]+>", "", str(text or "")).strip()
    clean = clean.rstrip("。")
    if not clean:
        return []
    parts = [p.strip() for p in re.split(r"[，。！？；;!?\n]+", clean) if p.strip()]
    lines: List[str] = []
    for p in parts:
        if _sub_visual_width(p) <= max_chars:
            lines.append(p)
            continue
        # 将中文单字、英文/数字连词与顿号拆成不可再分的原子 token
        atoms = re.findall(r"[A-Za-z0-9_.\-+×%]+|[\u4e00-\u9fff]|[^\s]", p)
        buf = ""
        for tok in atoms:
            sep = " " if (buf and buf[-1].isascii() and buf[-1].isalnum() and tok[0].isascii() and tok[0].isalnum()) else ""
            cand = buf + sep + tok
            if buf and _sub_visual_width(cand) > max_chars:
                lines.append(buf.strip("、 "))
                buf = tok
            else:
                buf = cand
        if buf.strip("、 "):
            lines.append(buf.strip("、 "))
    return lines or [clean]
