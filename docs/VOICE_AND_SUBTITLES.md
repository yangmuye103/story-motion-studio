# Breeze TTS 2 配音与声学对齐字幕复刻指南

`story-motion-studio` 已移除早期 `edge-tts` / `kokoro` / `qwen3_tts` / `openai_compat` 等多后端实现，统一收敛为 **Breeze TTS 2（`Breeze-TTS-2.cpp` + 内置 `explainer_gold` 锁定母带）**，同时支持**生成新视频时以音定画（Audio-First）**和**给已有 MP4 配音拟合（Fit-Video）**两条路线，无需 Python/PyTorch 虚拟环境、Whisper 对齐模型或系统预装 `ffmpeg`。

> 许可提示：`Breeze-TTS-2.cpp` 运行时代码为 Apache-2.0；**Breeze TTS 2 模型权重及其自托管输出仅限研究与非商业用途**。

---

## 一、全链路流程

```mermaid
flowchart LR
  T["口播文本 vo / .txt"] --> N["1. 发音清洗<br/>normalize.py + pronunciation.json"]
  N --> C{"整段 SHA-256<br/>缓存"}
  C -- "命中" --> M["4. 双模式对轨<br/>Audio-First / Fit-Video"]
  C -- "未命中" --> P["2. Breeze TTS 2<br/>explainer_gold 整段一条过"]
  P --> Q["3. 干声底噪 + 停顿谷切镜<br/>p05 <= -60dB / 80ms RMS"]
  Q --> M
  M --> A["5. -16 LUFS + 闪避混音<br/>bgmGainDb = -9.5 dB"]
  M --> S["6. 10ms RMS 能量谷字幕<br/>SRT / ASS 跨平台字体"]
  A --> X["7. MP4 封装 & 烧录字幕<br/>audio_qa.py + ffmpeg"]
  S --> X
```

---

## 二、内置锁定音色包（换机完全复刻）

仓库已固化 256 KB 的 **`explainer_gold`（黄金语速科普女解说）** 资产，位于 `studio/voice/presets/explainer_gold/`：

| 文件 | 大小 | 作用 |
| :--- | :---: | :--- |
| `explainer_gold.wav` | 251 KB | 永久母带（24 kHz 单声道干声，5.36s），跨平台/跨引擎重建音色的唯一源头 |
| `explainer_gold.breeze` | 4.4 KB | `Breeze-TTS-2.cpp` 预编码缓存，秒开跳过参考音编码；码本不兼容时自动回退 WAV 重建 |
| `preset.json` | <1 KB | 精确参考文本与固定默认配方（`quant=q8_0`、`cfgScale=1.0`、`seed=7`、`singleTake=true`、`leadPad=0.08`、`trailPad=0.14`、`padAfter=0.24`、`bgmGainDb=-9.5`、`maxSubChars=16`） |

- **跨机一致配方**：纯克隆一条过（不传 `--instruction`、`--cfg-scale 1.0`、`--split-chars 0`、`--seed 7`），按每镜 `4.3–4.6 字/秒` 控制文案密度即可全程 `1.00×` 原速自然输出，无需 `atempo` 变速。
- **差异边界**：换不同显卡驱动、量化档位（`q8_0` / `q4_k`）或推理引擎时，毫秒级停顿细节会有轻微浮动，不会逐字节完全一致。

---

## 三、另一台电脑怎么零基础复刻

### 1. 自动下载（默认，无需手工折腾）
首次运行配音命令时，`studio/voice/providers.py` 会自动把以下两项下到 `models/breeze-tts/`（支持断点续传，不污染全局环境，卸载时一并清除）：
- **运行时**：`Breeze-TTS-2.cpp` `v0.1.7` 预编译 Vulkan 二进制（约 70 MB；支持 Windows x64 与 Linux x64，NVIDIA / AMD / Intel 显卡通用，无需安装 PyTorch）。
- **权重**：`breeze-tts-2-q8_0.gguf`（默认 3.32 GB，接近无损；硬盘或显存偏紧可用 `--quant q4_k` 2.4 GB）。

也可提前单独预拉取：

```bash
python studio/voice/providers.py --setup --quant q8_0
```

> 若已在别处下好二进制或权重，直接设环境变量 `BREEZE_CLI` 和 `BREEZE_MODEL` 即可零拷贝复用。macOS / ARM Linux 暂无官方预编译包，需自行编译 [Breeze-TTS-2.cpp](https://github.com/HoppouAI/Breeze-TTS-2.cpp) 后设置 `BREEZE_CLI`。

### 2. 硬件与回退策略
- **6 GB+ 显存显卡（如 GTX 1660 Ti）**：默认 `device=auto` 直接走 Vulkan，生成 18 秒单条音频约 17 秒。
- **4 GB 显存或 Vulkan 报显存不足**：自动回退 `--te-cpu`（文本编码器放内存，省约 1 GB 显存），也可显式传 `--device te-cpu` 或纯 CPU `--device cpu`。

---

## 四、核心流水线说明

1. **整段一条过 + 80ms 平滑停顿谷切镜**：默认 `singleTake=true`，把整片台词一次合成（避免逐镜克隆的起调断层和“闪卡感”），再在 `±1.25s` 搜索窗内按 80ms 平滑 RMS 寻找最长静音停顿段中点切回各镜，实测典型底噪与句间切口均为 `-120.0 dB`。若需单句精修，可传 `--per-beat` 或设 `"singleTake": false`。
2. **干声底噪闸门 + 五道声学质检**：每轮生成检测 `p05_db` 底噪（阈值 `<= -60 dB` 拦截带混响的抽样）及停顿谷深度（`<= -32 dB`）；每镜检查时长 `< 0.35s`、近静音 `< -38 dBFS`、语速 `< 1.8` 或 `> 7.5 字/s`（异常自动换种子重试，最多 `max_retries=2` 次）。
3. **发音清洗与母带统一**：[pronunciation.json](../studio/voice/pronunciation.json) 单遍占位替换（解决 `π0.5`、`CCF-A`、`1080p30`、`225×` 等误读）；全轨统一响度至 `-16 LUFS` 并导出 `44100 Hz` 立体声纯净头 WAV 与 `192k` MP3（不加 EQ/混响）。
4. **声学能量谷吸附字幕 & 跨平台硬烧录**：在各镜真实 WAV 的 10ms RMS 曲线（`±0.45s`）寻谷底吸附断句，同步导出 `subtitles.srt` 与 `subtitles.ass`；按视频分辨率动态算字号/边距，Windows 用微软雅黑、macOS 用苹方、Linux 自动挂载内置 `NotoSansSC-VF.ttf`（切换 `cwd` 避开中文路径报错）。
5. **拟音 / BGM 自动闪避**：`sidechaincompress` 在人声出现时自动压低背景底轨（默认 `bgmGainDb=-9.5`），停顿间隙平滑回升。
6. **SHA-256 增量缓存**：整段一条过按 `(spoken_list, voice_cfg)` 缓存至 `segments/_take_full.wav`；`--per-beat` 模式按单镜独立缓存。

---

## 五、常用命令与剧本写法

### 剧本 `voice` 配置示例（`studio/content/<slug>.json`）

```json
{
  "voice": {
    "provider": "breeze",
    "speaker": "explainer_gold",
    "quant": "q8_0",
    "singleTake": true,
    "seed": 7,
    "burnSubs": true,
    "bgmGainDb": -9.5,
    "maxSubChars": 16,
    "pronunciation": {
      "story-motion-studio": "故事动效工坊"
    }
  }
}
```

完整示范见 [studio/content/v3_showcase_vo.json](../studio/content/v3_showcase_vo.json)。

### 命令行快捷入口

```powershell
# Windows：生成带 Breeze TTS 2 黄金女解说 + 字幕的示范视频
powershell -ExecutionPolicy Bypass -File dub.ps1 -Demo

# Windows：给已有 MP4 配音并烧录字幕（可选 -Quant q4_k / -Device te-cpu）
powershell -ExecutionPolicy Bypass -File dub.ps1 -Video demo.mp4 -Script lines.txt
powershell -ExecutionPolicy Bypass -File dub.ps1 -Video demo.mp4 -Text "第一句。第二句。"

# Windows：换用自己的 5–10 秒真人干声克隆
powershell -ExecutionPolicy Bypass -File dub.ps1 -Video demo.mp4 -Script lines.txt -RefAudio my_ref.wav -RefText "参考音频的精确文字。"
```

```bash
# macOS / Linux
bash dub.sh --demo
bash dub.sh --video demo.mp4 --script lines.txt
bash dub.sh --video demo.mp4 --text "第一句。第二句。" --quant q4_k --device te-cpu
```

> 离线/CI 冒烟测试可加 `--provider mock`（零模型、纯 NumPy 确定性测试音）。

---

## 六、产出文件

- **与视频联产时**（`compose_v3.py`）：`studio/out/compose_<slug>.mp4`、`compose_<slug>.srt`、`compose_<slug>.ass`、`compose_<slug>_vo_review.md`（逐镜时长、变速比、语速、底噪 `p05` 与人工核对表）。
- **独立配音已有 MP4 时**（`dub.ps1` / `dub.sh`）：`studio/out/vo_<slug>/` 下输出 `dubbed_<slug>_<ver>.mp4`、`vo_master.wav`、`vo_master.mp3`、`take_full_raw.mp3`、`mix_master.wav`、`subtitles.srt`、`subtitles.ass`、`timeline.json`、`review_vo.md`。
