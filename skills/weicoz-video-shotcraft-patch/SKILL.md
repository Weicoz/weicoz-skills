---
name: weicoz-video-shotcraft-patch
version: 1.8.1
description: 做解说片、讲解视频或产品宣传片的总入口：用户只点本 skill 即可，本 skill 会自行加载 video-shotcraft（镜头与画面流程）、weicoz-zero-tts（配音、字级对齐）及可选的 sound（Freesound 音效候选检索，衔接上游 sfx-source.py 验权测峰）。补 video-shotcraft 缺的环节：旁白当时钟的解说片顺序、字幕与安全区、色系连续、配音语速校准（主力 weicoz-zero-tts，兜底 edge-tts）、中文数字配音稿与多音字检查、选声线与识别回读、词级时间、素材选材（素材库与 AI 生成）与来源登记、声画同步与确定性检查、只重渲改动镜头、独立审查循环、过程卫生。 Compensation add-on for video-shotcraft full films: captions and safe zone, palette continuity, voice-speed calibration, SFX search bridge, sync and determinism checks, partial re-render, fresh-reviewer loop.
---

# video-shotcraft 补偿包

补 video-shotcraft 的缺口，不复制它的流程。主流程以 `video-shotcraft` 为准；本 skill 只追加下面几步。脚本路径相对本 skill 目录，`<工程>` 是 Remotion 工程根目录。

## 入口：只点本 skill，关联 skill 由本 skill 按需加载

用户做视频时只需调用本 skill，不必再单独点其它 skill。按阶段加载：

1. **`video-shotcraft`**：开工即加载，用它的模式选择、镜头卡、分镜、终检流程；本 skill 的各步插在它的流程里。
2. **`weicoz-zero-tts`**：有旁白时，在选声线、合成之前加载，用它的音色库、试听页、排队规则。本 skill 的 `calibrate-voice.py`、`voice-consistency.py`、`align-words.py` 都调用它的 `zero_tts.py`。
3. **`sound`（可选，本机已装时）**：需要从 Freesound 选 SFX 时加载，仅用它的搜候选与盲选信号判断（见第 2c 节）；未安装时自动回退 `video-shotcraft` 自带的 `sfx-source.py search --pages 3`。

按宿主的方式调用（Claude Code 用 Skill 工具，Codex 用 `$name`）。调用被拒或找不到时，按全局规则读该 skill 的原文 `SKILL.md` 执行，不判定为未安装（`sound` 为可选增强，确实未装时直接走回退）。已在本轮加载过就不重复加载。

## 0. 解说片：旁白是时钟
video-shotcraft 面向产品宣传片，时间线跟 BGM 节拍走。有旁白的解说片改用旁白当时钟，顺序固定：定稿 → 合成整片旁白（`calibrate-voice.py`，得到句界）→ 字级时间与识别回读（`align-words.py`，回读差异处理完才往下走）→ 按字级锚点写镜头节拍（`cueN@词`，帧号用 `align-words.py --find` 查）→ `check-sync.py` 核对 → 逐帧渲染后合入旁白。稿子或声线改了，从合成重来，`align-words.py` 必须重跑，时间按新旁白重排。video-shotcraft 核心理念 1–2（真实页面截图、从产品设计系统取 tokens）在有产品页面时照做；讲概念、讲模式的片子没有产品页面，视觉 tokens 在 `design-spec.md` 自定，并写明来源。细则见 [references/voice.md](references/voice.md)。

## 1. 简报前：补五个问题
读 [references/brief-addendum.md](references/brief-addendum.md)，把五项并入产品简报的 1–3 个提问：字幕是否烧录、字幕安全区、色系是否允许中途切换、配音语速目标、交付几个版本。交付版本默认只出一版（烧录字幕 + BGM）；用户没要求多版本时不额外渲无 BGM 版、无字幕版等交付件，要多版本时先问清。完成判据：五项在 `design-spec.md` 里各有明确值。

## 2. 有旁白时：配音校准
读 [references/voice.md](references/voice.md)。换配音后的时间线重排也在那里（`remap-timeline.py`、`make-captions.py`）。

```bash
python3 scripts/calibrate-voice.py <工程> --target <字/分钟> --voice <音色>  # 校准并写入旁白、句界、清单；设置了 ZERO_TTS_API_URL 时用 weicoz-zero-tts
python3 scripts/calibrate-voice.py <工程> --target <字/分钟> --dry-run      # 只试，不动工程
python3 scripts/calibrate-voice.py <工程> --target <字/分钟> --engine edge  # 兜底：weicoz-zero-tts 服务不可用时
python3 scripts/zh-numerals.py <工程>       # 字幕稿(vo/script-display，阿拉伯数字) → 配音稿(vo/script，中文数字)
python3 scripts/check-polyphones.py <工程>  # 多音字与易读错的词；高风险未处理时退出码 1
python3 scripts/align-words.py <工程> [--segs seg01,seg03] [--accept]  # 字级时间 + 识别回读（远端；有差异退出码 1）
python3 scripts/voice-consistency.py <工程> --voice <音色> [--fix]  # 逐句音高/音色漂移（weicoz-zero-tts；在远端计算，本机不装 numpy）
```
配音稿与字幕稿分开：`vo/script-display/` 写阿拉伯数字，是文案唯一来源；`vo/script/` 由 `zh-numerals.py` 生成，读音有歧义的词在 `vo/pronounce.json` 里映射。字幕由 `make-captions.py` 按句序号取字幕稿。校准前必须跑这两个脚本并看输出；**严禁给 `check-polyphones.py` 加 `|| true` 吞掉退出码 `1`**，重点盯防「去重/查重/重发/重置/重新」等 `chóng` 读音词（优先改稿为无歧义口语，保留术语则写 `vo/pronounce.json` 并试听+识别回读确认；纯看帧+SRT 的盲审抓不到多音字误读）。
选声线、合成后的识别回读、词级时间也在 voice.md：声线可以由代理按客观指标初筛，用户听过再定；合成后把旁白识别回文字与配音稿逐字比对；句内节拍引用 `vo/cues-words/` 的词级时间。
完成判据：`check-polyphones.py` 高风险为 0、需核对项已看过；`voice-consistency.py` 没有偏离句（weicoz-zero-tts）；识别回读只剩识别误差；实测字/分钟在容差内（edge ±2，weicoz-zero-tts ±5）；`vo/cues/segNN.json` 与 `src/vo-manifest.ts` 已生成；`align-words.py` 已生成 `vo/cues-words/segNN.json`，回读差异逐条听过（无差异或已 `--accept`）；`src/timing.ts` 按实测重排；`design-spec.md` 里的时长只写「见 timing.ts」。

## 2b. 用素材时：先问，先找素材库，再生成
读 [references/media.md](references/media.md)。先按镜头给出素材建议并问用户要不要；要的镜头先从 Pexels、Pixabay、Unsplash、Wikimedia Commons 找，合适度与质量优先；没有合适的或需要风格化时走 AI 生成，生成途径每次问用户，代理给提示词建议。素材库文件不入库、靠来源清单复原；AI 生成文件入库（`media/generated/`）。

```bash
python3 scripts/media-source.py search <工程> --q "<英文关键词>" --kind photo|video --shot <镜头>   # 候选与候选页
python3 scripts/media-source.py get <工程> <来源:编号> [--kind video] --shot <镜头> --picked-by "user|agent:理由"   # 下载、转码、登记（视频加 --kind video）
python3 scripts/media-source.py sheet <工程> --name <名> --files <生成候选...>   # AI 生成候选拼联系表
python3 scripts/media-source.py import <工程> <文件> --shot <镜头> --tool "<途径>" --prompt "<提示词>" --picked-by "…"  # 登记 AI 生成素材
python3 scripts/media-source.py fetch <工程>     # 克隆后复原（素材库重新下载，AI 生成从入库副本复制）
python3 scripts/media-source.py credits <工程>   # 署名清单与简介署名文字
python3 scripts/check-media.py <工程>            # 来源、许可、规格、署名、盗链检查
```
完成判据：`check-media.py` 无错误；需要署名的素材与「部分画面由 AI 生成」声明都在 `media/CREDITS.md`。

## 2c. 找音效（SFX）时：sound 搜候选 + sfx-source.py 下单测峰
画面素材归 2b，音效（SFX）衔接 `video-shotcraft` 的 `sound-design.md` / `sfx-sourcing.md`。为兼顾选材质量与工程留痕，**搜候选**与**下载入库**拆两步走（两边 ID 同为 `fs:<id>`，无需缓存直接互通）：

1. **搜候选（优先 `sound`）**：本机已装 `sound` skill 时，用它的 `scripts/sfx.py freesound "<英文关键词>" --license cc0`（接受署名加 `--license by`，需试听加 `--urls`，可用 `--sort short|rating|downloads`）并发拉 3 页相关性结果并按下载量重排；按下载量、评分人数与上传者描述筛出 `fs:<id>`。未装 `sound` 时回退 `video-shotcraft` 的 `assets/scripts/sfx-source.py search "<英文关键词>" --pages 3`。
2. **下载与测峰（一律走 `video-shotcraft`）**：把选定的 `fs:<id>` 直接交给 `video-shotcraft` 的 `assets/scripts/sfx-source.py get fs:<id>... --out-dir <工程>/public/audio/sfx`（接受 CC BY 时同传 `--license by`），由它重读详情页复核许可、生成 `audio-manifest.json`（含 SHA-256）与 `FREESOUND-CREDITS.md`，并自动用 ffmpeg 测出 10ms 能量峰值衔接 `sound-design.md` 偏移对齐。
3. **红线**：不得调用 `sound` 自带的 `clash_freesound.py --fix`（会改写本机代理配置）；不得直接用 `sound` 的 `get` 绕过许可复核与清单生成；商用片不得使用 `--license any` 混入 BY-NC。

完成判据：所用 SFX 均在 `<工程>/public/audio/sfx/audio-manifest.json` 与 `FREESOUND-CREDITS.md` 登记，且已按实测能量峰与管线输出偏移完成对齐。

## 3. 派镜头实现
读 [references/delegation.md](references/delegation.md) 套派单模板，完成判据以该文件为准：`check-shots.py` 无错误、`check-sync.py` 无红色、带字幕条的合成静帧已看。

```bash
python3 scripts/check-shots.py <工程>   # 类型检查是否真能跑、字号、非确定 API、字幕属性、色板
python3 scripts/check-sync.py <工程>    # 节拍帧与字级锚点（cueN@词）或句窗口的偏差
python3 scripts/align-words.py <工程> --find segNN 词   # 查词在镜头内的帧号
```

## 4. 修复轮次：只渲改动镜头
```bash
python3 scripts/render-shots.py <工程> --base <旧整片.mp4> --out <新整片.mp4> --ids s7,s8 --props '<与旧片相同的 props>' [--entry build]
```
镜头总帧数没变时才能用；变了就全片重渲。已预打包 `build/` 时传 `--entry build` 直接复用不重复打包；传源码入口（默认 `src/index.ts`）且重渲多段不相邻区间时，脚本自动先单次预打包到临时目录（或 `--bundle-dir` 指定目录）供各段复用，结束后清理临时目录。先验后渲的顺序见 [references/process-hygiene.md](references/process-hygiene.md)。完成判据：输出帧数等于 `timing.ts` 合计。
**注意：它是无声拼片**（分片用 `--muted` 渲、concat 只接视频流）。旁白在 composition 里的片子，用它拼出来的成片没有音轨；要么拼完自己 mux 回音频，要么直接全片重渲。

## 5. 交付前：独立审查循环
读 [references/review-loop.md](references/review-loop.md)。每轮派全新审查员，FAIL 就修、重渲、再派新审查员，直到结论 PASS（无高、无中）。

```bash
python3 scripts/extract-review-frames.py <工程> <成片.mp4> <证据目录>     # 联系表 + 每句旁白帧号
python3 scripts/check-caption-overlap.py <工程> --plain <无字幕画面.mp4>   # 字幕遮挡扫描
python3 scripts/check-audio.py <工程> --final <成片.mp4> --out <证据目录> --listen   # 响度、旁白与背景差、成片可懂度、接缝；agy 试听
```
完成判据：`check-audio.py` 无红项；最后一轮报告结论是 PASS；轮次与遗留低项写进交付说明；每轮都有完整报告（在回复里，或在约定路径的文件里）。

## 5b. 竖屏短片
画幅 9:16 时读 [references/vertical.md](references/vertical.md)：安全区、字幕条位置、镜头开头不留空屏、限幅后合成保帧数。

## 6. 全程：过程卫生
读 [references/process-hygiene.md](references/process-hygiene.md)：凭据不进输出、等完成通知、依赖真装好、先验后渲。完成判据：会话输出里没有环境变量或进程参数；渲染都已收到完成通知。
