# story-motion-studio · 一键安装的 AI 代码动效视频技能工坊（Brik V3）

**一行命令装进你的 AI Agent（Claude Code / Codex / Cursor / Antigravity / Windsurf / OpenCode）——输入想做的视频内容，自动推荐并挑选合适模板，一键产出 1080p 30fps 带物理 Foley 配乐的正式成片 MP4。**

本仓库是**100% 自包含离线出片引擎**：已随仓打包全部 **88 类参数化动效引擎**、**133 个可播模板预设**、**9 套题材自由组合配方**、**内置中文字体（NotoSansSC）+ GSAP + Three.js**、**12 套共 1,500 帧免装 Blender 预烘焙 3D 序列帧**、**3 张快闪商业摄影素材**、**8 帧无头浏览器硬质检**与 **NumPy 物理 Foley 配乐合成器**。同一份 JSON 剧本换任意电脑、换任意大模型，逐帧 100% 复刻。

- **在线交互画廊 & V3 自由组合编排台（133 实例，主推「积木物理 V3」52 项）**：[打开在线画廊](https://yangmuye103.github.io/story-motion-studio/)
- **示范成片下载/观看**：[《$\pi_{0.5}$ 开放世界泛化》40.4s 完整成片](showcase/compose_v3_pi05.mp4)
- **AI Agent 技能入口**：[SKILL.md](SKILL.md) · [AGENTS.md](AGENTS.md) · [CLAUDE.md](CLAUDE.md) · [AI 配音与字幕技术](docs/VOICE_AND_SUBTITLES.md) · [网页大模型提示词](docs/PROMPT_FOR_ANY_MODEL.md)

---

## 0 基础 3 步上手（复制即用 · 全隔离零残留）

### 第 1 步：一行命令一键下载安装

**Windows（打开 PowerShell 粘贴回车）：**

```powershell
irm https://raw.githubusercontent.com/yangmuye103/story-motion-studio/main/install.ps1 | iex
```

**macOS / Linux（打开终端粘贴回车）：**

```bash
curl -fsSL https://raw.githubusercontent.com/yangmuye103/story-motion-studio/main/install.sh | bash
```

**也支持通用 Skills CLI：**

```bash
npx skills add yangmuye103/story-motion-studio
```

> **新手友好**：没装 Git 会自动改下 ZIP/tar.gz 压缩包；国内下载 Python/npm 依赖超时会自动切清华/npmmirror 镜像；自动注册 **Claude Code / Codex / Cursor / Antigravity** 四大技能目录；全部依赖（独立 `.venv` + 内置 `ffmpeg` + 配音引擎）严格收拢在技能目录内，**不污染你原本的电脑环境**。

### 第 2 步：打开 AI 软件，直接发一句话

- **做带 AI 配音 + 同步中文字幕的新视频**：
  > `/story-motion-studio 用男声配音并对齐中文字幕，把这段内容做成 25 秒讲解视频：……`
- **做无声高能快闪视频**：
  > `/story-motion-studio 按 14 秒快闪发布风格给我们的新产品做一条宣发短片：……`
- **给已有 MP4 视频配音加字幕**：
  > `/story-motion-studio 给这个 demo.mp4 配一段女声旁白并烧录同步字幕：“第一句。第二句。”`

### 第 3 步：不想用了？一行命令 0 残留彻底卸载

**Windows（PowerShell）：**

```powershell
irm https://raw.githubusercontent.com/yangmuye103/story-motion-studio/main/uninstall.ps1 | iex
```

**macOS / Linux（Terminal）：**

```bash
curl -fsSL https://raw.githubusercontent.com/yangmuye103/story-motion-studio/main/uninstall.sh | bash
```

> **新手排障 3 条**：
> 1. **提示缺 Python 或 Node**：Windows 直接粘贴运行 `winget install -e --id Python.Python.3.12` 与 `winget install -e --id OpenJS.NodeJS.LTS`；macOS 运行 `brew install python node` 后重跑第 1 步。
> 2. **想先不接 AI 直接体验配音成片**：Windows 运行 `powershell -ExecutionPolicy Bypass -File "$env:USERPROFILE\.agents\skills\story-motion-studio\dub.ps1" -Demo`；macOS/Linux 运行 `bash ~/.agents/skills/story-motion-studio/dub.sh --demo`。
> 3. **支持哪些 AI 客户端**：Antigravity / Claude Code（`/story-motion-studio`）、Codex（`$story-motion-studio`）、Cursor / Windsurf / OpenCode（对话中说「调用 `story-motion-studio` 技能」）。

> 若只想释放磁盘空间（仅清缓存、临时渲染和隔离依赖，保留代码），可运行本地脚本加 `-CacheOnly`（Windows）或 `--cache-only`（macOS / Linux）。

### 全隔离 4 大类文件归类总表（均记账于 `.install-manifest.json`）

| 归类 | 具体路径（全部收拢在安装目录下） | 卸载时处理 |
| :--- | :--- | :--- |
| **① 技能代码与离线素材** | `~/.agents/skills/story-motion-studio/`（88 套引擎、133 场景、字体、1,503 离线素材） | 连根删除 |
| **② 专属隔离软件运行时** | `.venv/`（独立 Python `numpy` + `imageio-ffmpeg` 内置 `ffmpeg` + 配音依赖）、`studio/runtime/node_modules/`（`puppeteer-core`） | 彻底删除（不碰全局 Python/npm） |
| **③ 专属缓存与临时产物** | `.cache/`（`pip`/`npm`/`puppeteer` 缓存）、`models/`、`studio/build/`、`studio/out/`、`__pycache__/`、系统临时目录 `puppeteer_dev_chrome_profile-*` | 彻底清空 |
| **④ Agent 技能注册链接** | `~/.claude/skills/story-motion-studio`、`~/.codex/skills/story-motion-studio`、`~/.cursor/skills/story-motion-studio`、`~/.gemini/config/skills/story-motion-studio` | 精准断开移除 |

---

## AI 配音与声学对齐字幕（Breeze TTS 2）

内置 `studio/voice/` 配音引擎与 **256 KB 锁定母带 `explainer_gold`（黄金语速科普女解说）**，已移除旧版 `edge-tts` / `kokoro` / `qwen3_tts` / `openai_compat` 后端。支持**从零做新视频时以音定画（Audio-First）**和**给已有 MP4 配音拟合（Fit-Video）**两条路线，无需 PyTorch 环境、Whisper 对齐模型或系统预装 `ffmpeg`：

- **一键复刻**：换机运行 `dub.ps1` / `dub.sh` 或 `compose_v3.py` 时，首次会自动下载 `Breeze-TTS-2.cpp` `v0.1.7` 预编译 Vulkan 二进制（~70 MB）和 `breeze-tts-2-q8_0.gguf`（3.32 GB，可选 `--quant q4_k` 2.4 GB）到 `models/breeze-tts/`；也可先跑 `python studio/voice/providers.py --setup` 或用 `BREEZE_CLI` / `BREEZE_MODEL` 复用已有文件。
- **整段一条过 + 80ms 停顿谷切镜**：默认 `singleTake: true`、`cfgScale: 1.0`、`seed: 7`，一次合成整片台词再按平滑静音谷切回各镜，实测典型底噪与句间切口均为 `-120.0 dB`（无回音、无“念闪卡”断层），全程 `1.00×` 原速。
- **发音清洗与母带规范**：单遍占位替换字典（[pronunciation.json](studio/voice/pronunciation.json)）解决 `π0.5`、`CCF-A`、`1080p30`、`225×` 等误读；自动校验 `p05 <= -60 dB` 干声底噪与语速异常，统一 `-16 LUFS`（`44100 Hz` 立体声纯净头 WAV + `192k` MP3），并用 `sidechaincompress` 对背景拟音做 `-9.5 dB` 自动闪避。
- **声学能量谷吸附字幕 & 跨平台硬烧录**：在各镜真实 WAV 的 10ms RMS 曲线寻谷底吸附气口，同步导出 `SRT` 与 `ASS`；Windows 用微软雅黑、macOS 用苹方、Linux 自动挂载内置 `NotoSansSC-VF.ttf`。
- **自定义克隆与测试兜底**：传 `--ref-audio` + `--ref-text` 可换用任意 5–10 秒真人干声；`--provider mock` 仅供离线/CI 冒烟测试。

> 许可提示：`Breeze-TTS-2.cpp` 运行时为 Apache-2.0；Breeze TTS 2 模型权重仅限**研究与非商业用途**。

完整复刻步骤、硬件回退（`--device te-cpu` / `cpu`）与参数说明见 **[docs/VOICE_AND_SUBTITLES.md](docs/VOICE_AND_SUBTITLES.md)**。

---

## 仓库内置全套出片清单（做一条视频所需全部打包在内）

| 必备环节 | 仓库内对应资产/工具 | 说明 |
| :--- | :--- | :--- |
| **交互式技能与一键装卸** | `SKILL.md` / `AGENTS.md` / `CLAUDE.md` / `install.{ps1,sh}` / `uninstall.{ps1,sh}` | 一键隔离安装、4 大类清单记账与一键 0 残留卸载 |
| **88 类参数化动效引擎** | `studio/shots/*.html` + `studio/engine/registry.json` | 46 类积木物理 V3（含 6 套快闪模板）+ 6 转场 + 25 专业图表/多风格 + 11 V2 |
| **133 个现成场景与 9 套配方** | `studio/scenes/*.json` + `studio/engine/brik_v3_recipes.json` | 覆盖快闪发布、论文精读、硬核科普、产品发布、财经复盘、PK 评测等 |
| **离线字体与动画运行时** | `studio/runtime/fonts/NotoSansSC-VF.ttf`、`gsap.min.js`、`three.min.js`、`v3_transitions.js` | 100% 离线打包，换机不缺字、不断网、不漂移 |
| **1,503 个离线 3D 与摄影素材** | `studio/assets/b3d_*` + `pi05_3d`（12 套 1,500 帧）+ `fast_launch/`（3 张写实摄影） | **不装 Blender 也能直接出 3D 棚拍特效与写实云层快闪** |
| **前置校验与 8 帧硬质检** | `studio/schema/v3_film.schema.json`、`studio/engine/validate.py`、`studio/engine/qa.mjs` | 出片前自动拦下文字重叠、边缘裁切、超长孤字与末尾句号 |
| **确定性逐帧渲染与配乐** | `studio/runtime/render_cdp.mjs`、`studio/engine/compose_v3.py`、`studio/engine/score_v3.py` | 无头 Chrome 精确步进 `tl.time(t)` + NumPy 合成 112 BPM 物理 Foley 音轨 |
| **AI 配音与精准字幕对齐** | `studio/voice/`、`dub.ps1`、`dub.sh`、`studio/content/v3_showcase_vo.json` | 含 `vo` 自动走 Audio-First 配音定镜长、Foley 闪避混音与声学谷吸附字幕；也支持给已有 MP4 一键配音（跨平台自适应字体/横竖屏） |
| **视觉审片与多轮增量打磨** | `studio/engine/review_v3.py`、`studio/engine/contact_sheet.py`、`docs/REVIEW_RUBRIC.md` | 自动生成 `*_audit.png`（3 时刻）+ `*_review.md` 六维审片单，支持 `--ver v2` 单镜 SHA-256 增量快渲 |
| **交互式本地与在线画廊** | `studio/engine/gallery.py`、`studio/gallery/` | 133 实例实时试播与「V3 自由组合编排台」一键导出剧本 JSON |

---

## 主推模块：积木物理 V3（46 内容积木 × 6 几何转场 × 9 套自由组合配方）

| 叙事功能 | 积木物理 V3 原生模板（均可自由混搭、无限组合） |
| :--- | :--- |
| **开场与观点（11）** | `v3_slash_title`（光束切字竖幕）、`v3_sky_collage`（写实云层拼贴）、`v3_avatar_sweep`（徽标链扫屏落版）、`v3_hook`（几何开场）、`v3_question`（悬念发问）、`v3_myth`（误区打破）、`v3_spotlight`（术语精讲）、`v3_dialogue`（双人问答）、`v3_cards`（三大支柱弹牌）、`v3_quote`（金句反转）、`v3_finale`（包豪斯落版） |
| **数据与指标（10）** | `v3_odometer`（四列电光黄滚轮）、`v3_metric`（大数字爆点）、`v3_counter`（三联翻牌）、`v3_chart`（柱图生长）、`v3_donut`（占比环图）、`v3_squeeze`（上限压缩）、`v3_progress`（四维进度条）、`v3_delta`（跃升箭矢）、`v3_heatmap`（4×4 热力矩阵）、`v3_sparkcards`（四联趋势墙） |
| **对比与筛选（7）** | `v3_compare`（撞色对比）、`v3_cull`（逐条消去）、`v3_switch`（物理开关翻转）、`v3_vs`（三回合 PK）、`v3_spectrum`（光谱定位）、`v3_before_after`（滑杆前后对比）、`v3_pros_cons`（红绿优势局限） |
| **流程与演进（7）** | `v3_steps`（三步接力）、`v3_timeline`（弹珠时间轴）、`v3_checklist`（清单打钩）、`v3_loop`（三步闭环）、`v3_relay`（四阶弹跳接力）、`v3_roadmap`（S 形弯道路线图）、`v3_fork`（一分三路由分流） |
| **架构与机理（11）** | `v3_pill_wall`（满屏蓝胶囊矩阵）、`v3_ui_bento`（四角微交互 UI）、`v3_bento`（四格亮点）、`v3_code`（代码聚光）、`v3_equation`（积木组合公式）、`v3_layers`（四层积木叠塔）、`v3_hub`（中心放射生态）、`v3_pyramid`（四层金字塔）、`v3_blueprint`（输入引擎输出蓝图）、`v3_three`（零 Blender 实时 Three.js 3D：机械臂/四层架构） |
| **6 套几何转场（`outWipeType`）** | `pill`（超级胶囊横扫）、`blinds`（四色百叶斜切）、`blocks`（积木矩阵翻面）、`split`（双开舞台推门）、`star`（星芒花瓣绽放）、`iris`（三环弹性圆球）— `compose_v3.py` 自动按镜轮换；快闪直切可设 `"autoWipe": false` |

> 除主推「积木物理 V3（52 项）」外，画廊同时内置 **12 套 Blender 5.3 棚拍 3D 场景**与 **69 套多风格/图表/UI/V2 通用模板**（共 133 项），可在画廊顶栏一键按模块或功能切换，并直接用「V3 自由组合编排台」导出可执行剧本 JSON。

---

## 视觉效果一览

### 1. 学术科普与论文精读风（BUCK × Google 明快几何物理风 · V3）

> 实战样例：Physical Intelligence 论文《$\pi_{0.5}$: Open-World Generalization》八镜无缝连贯可视化（暖云白 / Google 红 / 黄 / 蓝 / 绿五色世界 + 几何铺屏转场 + 36 处物理 Foley 音效）。

![π0.5 八镜无缝连贯成片总览](showcase/pi05_8beat_sheet.png)

### 2. Blender 5.3 明快棚拍 3D 机械臂与芯片特效（内置 12 套预烘焙帧，不装 Blender 直接出片）

![Blender 5.3 明快棚拍 3D 机械臂特写](showcase/pi05_blender_3d.png)

---

## 手动命令行快速上手（开发与调试）

```bash
# 1. 克隆并一键补齐依赖与体检
git clone https://github.com/yangmuye103/story-motion-studio.git
cd story-motion-studio
python studio/engine/doctor.py --install

# 2. 启动本地交互画廊（133 实例 + 自由组合编排台）
cd studio
python engine/gallery.py
python -m http.server 8341 --bind 127.0.0.1
# 浏览器打开 http://127.0.0.1:8341/gallery/index.html

# 3. 校验并一键生成正式 MP4 + Foley 配乐 + 拼图/三时刻审片图/审片单
python engine/validate.py content/v3_pi05.json
python engine/compose_v3.py content/v3_pi05.json --ver v1
# 产出：
#   studio/out/compose_v3_pi05.mp4        （正式成片 & _v1.mp4 快照）
#   studio/out/compose_v3_pi05_sheet.png  （每镜高光拼图）
#   studio/out/compose_v3_pi05_audit.png  （3×N 每镜 22%/62%/88% 三时刻审片图）
#   studio/out/compose_v3_pi05_review.md  （六维定性+定量自我审片单）
# 二轮交互微调只需改对应镜头 JSON 并重跑，未改动镜头自动命中缓存秒过：
python engine/compose_v3.py content/v3_pi05.json --ver v2

# 4. 单镜调试与硬质检
python engine/build.py --list
python engine/build.py scenes/v3_chart__scaling.json --qa
python engine/build.py scenes/v3_chart__scaling.json --render
```

### 网页版大模型零门槛出片

即使不在本地代码 Agent 中，也可以把 [docs/PROMPT_FOR_ANY_MODEL.md](docs/PROMPT_FOR_ANY_MODEL.md) 连同你的素材发给任意网页大模型（ChatGPT / DeepSeek / Claude / Gemini / Kimi），将生成的 JSON 保存为 `studio/content/my_topic.json`，运行 `python engine/compose_v3.py content/my_topic.json` 即可得到完全同品质的成片。

---

## 仓库目录结构

```text
story-motion-studio/
├── README.md                  # 项目总览与一键安装指南
├── install.ps1 / install.sh   # Windows / macOS / Linux 一键隔离安装（.venv + .cache + 清单）
├── uninstall.ps1 / uninstall.sh # Windows / macOS / Linux 一键 0 残留彻底卸载（4 大类全清）
├── SKILL.md                   # AI Agent 核心技能指令（内容解析→选模板→质检→出片）
├── AGENTS.md / CLAUDE.md      # 跨模型统一制片铁律（Codex / Cursor / Claude Code / Antigravity）
├── requirements.txt           # Python 依赖（numpy + imageio-ffmpeg + soundfile）
├── dub.ps1 / dub.sh           # 跨平台一键 Breeze TTS 2 视频配音 + 字幕对齐入口
├── NOTICE.md                  # 第三方字体与运行时归属说明
├── index.html                 # GitHub Pages 入口（直达 133 实例在线画廊）
├── docs/
│   ├── DATAFLOW.md            # 8 阶段完整确定性数据流、跨机复刻与维护 SOP
│   ├── REVIEW_RUBRIC.md       # 六维定性自我审片标准与门禁自修速查表
│   ├── VOICE_AND_SUBTITLES.md # Breeze TTS 2 配音、explainer_gold 母带复刻与字幕对齐指南
│   ├── BLENDER_STUDIO_GUIDE.md # Blender 5.3 明快棚拍 3D 资产制作规范
│   └── PROMPT_FOR_ANY_MODEL.md # 给任意网页大模型即贴即用的单次制片提示词
├── showcase/                  # 示范成片 MP4（π0.5 论文精读）与预览拼图
└── studio/                    # 100% 自包含确定性代码动效核心引擎
    ├── schema/                # v3_film.schema.json 严格剧本契约
    ├── engine/                # doctor / validate / build / compose_v3 / review_v3 / contact_sheet / gallery / qa / score_v3 / registry
    ├── voice/                 # Breeze TTS 2 配音 Harness（presets/explainer_gold 锁定母带、停顿谷切镜、SRT/ASS 对齐）
    ├── runtime/               # 内置 NotoSansSC 字体、GSAP、Three.js、v3_transitions、render_cdp.mjs、package.json
    ├── assets/                # 12 套共 1,500 帧预烘焙 Blender 3D 序列帧 + 3 张快闪实拍摄影素材
    ├── shots/                 # 88 类 QA 通过的参数化 HTML 动效模板
    ├── scenes/                # 133 个开箱即用单镜 JSON 示例（同时作为槽位字典）
    ├── content/               # 完整多镜正式剧本（v3_pi05.json / v3_showcase.json 等）
    └── gallery/               # 133 实例交互画廊与 V3 自由组合编排台
```
