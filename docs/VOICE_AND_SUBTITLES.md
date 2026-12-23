# AI 配音与声学对齐字幕技术说明

`story-motion-studio` 内置一套零显存起步、可插拔多后端的配音与字幕对齐引擎（位于 `studio/voice/`），同时支持**生成新视频时以音定画（Audio-First）**和**给已有 MP4 配音拟合（Fit-Video）**两条路径。整条链路不需要 Whisper/ASR 强制对齐模型，也不依赖系统预装 `ffmpeg`。

---

## 一、全链路架构

```mermaid
flowchart LR
  T["口播文本 vo / .txt"] --> N["1. 发音清洗<br/>normalize.py + 词典"]
  N --> C{"SHA-256<br/>单镜缓存"}
  C -- "命中" --> M["4. 双模式对轨<br/>Audio-First / Fit-Video"]
  C -- "未命中" --> P["2. 多后端 TTS<br/>providers.py"]
  P --> Q["3. 五道声学门禁<br/>失败自动换种子重试"]
  Q --> M
  M --> A["5. 响度统一 & 闪避混音<br/>-16 LUFS + sidechaincompress"]
  M --> S["6. 声学能量谷字幕<br/>10ms RMS → SRT / ASS"]
  A --> X["7. MP4 封装 & 烧录字幕<br/>audio_qa.py + ffmpeg"]
  S --> X
  X --> R["审听单 review_vo.md<br/>+ 三时刻 audit.png"]
```

---

## 二、六项核心技术原理

### 1. 双模式音画对轨（绝不音画错位）

- **`audio-first`（新建视频默认，`compose_v3.py` 自动触发）**：剧本任意镜头含 `vo` 时，引擎先合成每镜 WAV、裁掉首尾多余静音并补固定呼吸留白（`leadPad=0.12s`、`trailPad=0.24s`、`padAfter=0.28s`），再用真实语音时长反写各镜 `beat.dur`（默认 `max(orig_dur, vo_dur + padAfter)`）。动画按同步后的镜长渲染，避免先写死画面再硬拉人声。
- **`fit-video`（已有视频默认，`dub.ps1` / `dub.sh` 触发）**：先用 `ffmpeg -hide_banner -i` 解析视频真实时长、宽高与原音轨存在性（不依赖 `ffprobe`）。有显式 `dur` 时按比例缩放，纯文本 `.txt` 未写时间槽时按各句视觉音节数权重切分槽位。若单镜语音超过 `slot_dur - 0.14s`，自动用 `ffmpeg atempo` 链式滤镜（每级约束在 `0.5–2.0`）做无变调压缩拟合；压缩比 `> 1.25×` 时在审听单标记 `WARN`，提示精简文案。

### 2. 单遍占位发音清洗（防误读、防二次替换）

中文科技/学术稿常见英文缩写、数字倍率与复合词（如 `π0.5`、`CCF-A`、`1080p30`、`225×`），直接丢给 TTS 容易念错或吞字。[normalize.py](../studio/voice/normalize.py) 通过两步解决：

1. **长词优先的单遍占位替换**：按词典键长度降序匹配（英文数字词带边界检查、忽略大小写），先替换成 `\x00P{idx}\x00` 临时占位符，最后统一回填，避免短词二次命中长词的替换结果（例如 `1080p30`→`1080P 三十帧` 后不再被 `1080p` 重复匹配）。
2. **数值与符号规则化**：自动把区间（`a-b`）、约等百分比（`~15%`）、百分比（`85%`）和倍率（`225×`）转写为自然中文读法（如 `225倍`）。默认词典见 [pronunciation.json](../studio/voice/pronunciation.json)，单条视频可通过剧本 `voice.pronunciation` 局部覆盖或追加。

### 3. 五道声学门禁 + 响度统一与兼容母带

每镜原始音频经 `providers.py` 统一转为 `24000 Hz` 单声道 PCM-16 WAV 后，由 [audio_qa.py](../studio/voice/audio_qa.py) 执行以下处理：

- **首尾裁切与气口标准化**：按 10ms RMS 能量帧（阈值 `-42 dBFS`）裁掉多余空白，前补 `leadPad`、后补 `trailPad`。
- **峰值防爆音**：峰值 `> 0.95` 时等比回落至 `0.84`（约 `-1.5 dBFS`）。
- **硬声学校验**：
  - `FAIL`（触发换种子自动重试，最多 `max_retries=2` 次）：时长 `< 0.35s`、总电平 `< -38 dBFS`（近静音）、有效字数 `≥ 4` 时语速 `< 1.8 字/s`（疑复读）或 `> 7.5 字/s`（疑吞字截断）。
  - `WARN`（保留但写入审听单提醒）：语速落在 `2.5–6.2 字/s` 舒适区外，或句中最大停顿 `> 1.6s`。
- **母带导出规范**：全轨按 `loudnorm=I=-16:TP=-1.5:LRA=11` 统一响度，并导出为全平台通用的 **`44100 Hz` 立体声 PCM-16 WAV**（加 `-map_metadata -1 -fflags +bitexact` 去除易引起部分播放器异常的 `LIST/INFO` 附加块），同时附带 **`192 kbps` MP3** 供快速试听与分发。

### 4. 声学能量谷吸附字幕 & 跨平台零乱码烧录

不用额外下载几百 MB 的 ASR/Whisper 模型，直接利用每镜已有的干净 WAV 对齐断句时刻：

1. **视觉宽度原子断句**：按汉字 `1.0`、ASCII `0.55` 计算显示宽度（横屏默认 `maxSubChars=18`，竖屏默认 `14`），切行时把英文词和数字串视为不可拆原子 token，避免 `CCF-A`、`225×` 被从中间折断。
2. **10ms RMS 能量谷底吸附**：在真实活跃语音段 `[local_t0, local_t1]` 内先按各行朗读音节权重估算初始切分点，再在每个切分点 `±0.45s` 窗口内寻找 10ms RMS 能量最低点，把字幕切换吸附到说话人的真实气口停顿处。
3. **软硬字幕同源 + 跨平台字体**：同一份时间轴同步导出 `subtitles.srt`（供剪映/B 站二次编辑）和 `subtitles.ass`。ASS 根据视频实际 `(width, height)` 动态计算 `PlayResX/PlayResY`、字号（横屏 `round(H×0.0426)`，竖屏 `round(W×0.042)`）和底部安全边距（横屏 `round(H×0.022)`，竖屏 `round(H×0.06)`），并按系统自动选字体：
   - **Windows**：`Microsoft YaHei`
   - **macOS**：`PingFang SC`（配合仓库内置 `studio/runtime/fonts/NotoSansSC-VF.ttf` 兜底）
   - **Linux**：`Noto Sans SC`（自动通过相对路径 `fontsdir` 加载仓库内置 `NotoSansSC-VF.ttf`）
4. **规避中文路径解析坑**：`mux_video_with_audio` 执行 `ffmpeg` 烧录时把 `cwd` 切到 ASS 所在目录，仅传纯文件名 `ass=subtitles.ass` 与相对 `fontsdir`，彻底避免 Windows 盘符冒号或中文目录导致 `libass` 报错。

### 5. Foley / 原音轨自动闪避混音

无论是 `compose_v3.py` 合成的 112 BPM 物理 Foley 配乐，还是已有 MP4 自带的背景音，混音时都通过 `ffmpeg` 的 `sidechaincompress` 滤波链处理：

- 底轨按 `bgmGainDb`（默认 `-8 dB`）循环裁齐至总时长；
- 人声轨一分为二（`asplit=2`），一路作为侧链触发信号，检测到人声时自动压低底轨（`threshold=0.03:ratio=8:attack=25:release=260:makeup=1`），停顿间隙平滑回升；
- 最终经 `alimiter=limit=0.95` 限幅防削波。

### 6. 单镜 SHA-256 增量缓存（改一句只重跑一镜）

每镜以 `(spoken_text, provider, speaker, modelId, speed, rate, pitch, refAudioSha, instruct, seed, leadPad, trailPad)` 计算 SHA-256。制作人审听后改第 3 镜台词或补一个发音词典条目并重跑 `--ver v2` 时，其余未改动镜头直接命中 `segments/vo_NN.wav` 缓存跳过合成，仅重跑改动镜与混音封装。

---

## 三、5 后端可插拔架构

[providers.py](../studio/voice/providers.py) 统一封装 5 个后端，全部标准化输出 `24000 Hz` 单声道 WAV，模型与临时文件严格收拢至 `<REPO>/models/` 和 `<REPO>/.cache/`：

| 后端 (`provider`) | 特点 | 硬件 / 依赖 | 适用场景 |
| :--- | :--- | :--- | :--- |
| **`edge`**（默认） | 微软神经语音，中文自然度高，内置 3 次指数退避重试（`1.5s / 3.0s`） | 联网、零显存，随 `requirements.txt` 默认安装 | 日常出片、零配置试听 |
| **`kokoro`** | `Kokoro-82M-v1.1-zh` ONNX，100% 离线开源 | 纯 CPU 或低显存；需安装 `requirements-kokoro.txt` 并放权重至 `models/kokoro-v1.1-zh/` | 离线环境、批量稳定合成 |
| **`qwen3_tts`** | `Qwen3-TTS-12Hz-0.6B`，支持 3 秒参考音频零样本克隆与 HTTP 转发；针对 6GB Turing 卡强制 `float16`，结束即调 `release_gpu()` | NVIDIA 6GB+（如 GTX 1660 Ti）或本地服务；依赖见 `requirements-qwen3-gpu.txt` | 固定个人/品牌音色克隆 |
| **`openai_compat`** | 对接任意 `/v1/audio/speech` 服务（自建 IndexTTS / CosyVoice / Fish Speech / 商业 API） | 配置 `voice.baseUrl` 与环境变量 `TTS_API_KEY` | 团队自建集群或商业音色 |
| **`mock`** | 纯 NumPy 确定性调幅语音（模拟 `4.2 字/s` 音节起伏） | 无网、零模型 | CI 冒烟与流程调试 |

可选离线依赖安装示例（装入隔离 `.venv`，不污染全局环境）：

```bash
# Kokoro 离线依赖（模型权重 kokoro-v1.1-zh.onnx / voices-v1.1-zh.bin / config.json 放入 models/kokoro-v1.1-zh/）
.venv/Scripts/python.exe -m pip install -r studio/voice/requirements-kokoro.txt

# Qwen3-TTS GPU 依赖（以 PyTorch cu124 为例）
.venv/Scripts/python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu124
.venv/Scripts/python.exe -m pip install -r studio/voice/requirements-qwen3-gpu.txt
```

> macOS / Linux 把 `.venv/Scripts/python.exe` 替换为 `.venv/bin/python`。

---

## 四、剧本 `voice` 字段与中文音色别名

在 `studio/content/<slug>.json` 顶层添加可选 `voice` 对象，在需要配音的镜头里加 `"vo"` 字段（允许句尾句号，校验器会自动跳过画面文案句号红线与视觉字数上限）：

```json
{
  "voice": {
    "provider": "edge",
    "speaker": "男声",
    "speed": 1.05,
    "burnSubs": true,
    "bgmGainDb": -8.0,
    "maxSubChars": 16,
    "pronunciation": {
      "story-motion-studio": "故事动效工坊"
    }
  }
}
```

| 别名（`speaker` / `--voice`） | 映射 `edge` 音色 |
| :--- | :--- |
| `男声` / `沉稳` | `zh-CN-YunxiNeural` |
| `女声` / `知性` | `zh-CN-XiaoxiaoNeural` |
| `解说` / `新闻` | `zh-CN-YunjianNeural` |
| `温暖女声` | `zh-CN-XiaoyiNeural` |

> 也支持直接传入完整音色 ID。命令行覆盖选项：`compose_v3.py` 支持 `--voice`、`--provider`、`--no-vo`、`--no-subs`。完整四镜示例见 [studio/content/v3_showcase_vo.json](../studio/content/v3_showcase_vo.json)。

---

## 五、产出文件与已知边界

- **与视频联产时**（`compose_v3.py`）：`studio/out/compose_<slug>.mp4`（含配音闪避混音与硬字幕）、`compose_<slug>.srt`、`compose_<slug>.ass`、`compose_<slug>_vo_review.md`（逐镜时长、变速比、语速、RMS、发音替换日志与人工试听核对表），且 `compose_<slug>_audit.png` 会直接截取烧录后的硬字幕帧供审片检查遮挡。
- **独立给已有 MP4 配音时**（`dub.ps1` / `dub.sh`）：产物在 `studio/out/vo_<slug>/` 下（含 `dubbed_<slug>_<ver>.mp4`、`vo_master.wav`、`vo_master.mp3`、`mix_master.wav`、`subtitles.srt`、`subtitles.ass`、`timeline.json`、`review_vo.md`）。
- **已知边界**：`edge` 需联网访问微软 TTS 服务；极少数生僻新词或多音字首次可能读偏，查 `review_vo.md` 后补入 `voice.pronunciation` 增量重跑即可固定。
