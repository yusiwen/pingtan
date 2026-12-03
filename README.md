# slidecast · 材料/视频 → PPT → 带口播的演讲视频

一条命令出片。两种输入都吃：**课程文案（pdf/docx/pptx/md/网页）** 和 **现成的视频/音频（走 ASR 转文字）**。
全本地、免费：LibreOffice + pdftoppm + ffmpeg + edge-tts + faster-whisper，不要任何 API key。

```bash
cd ~/git/slidecast

# 文案 → 视频（3 分钟）
.venv/bin/python slidecast.py run 第3讲.pdf --minutes 3

# 视频 → 新视频（先把原片讲的内容转成文字，再重新排版配音）
.venv/bin/python slidecast.py run 录屏.mp4 --minutes 3 --asr-model small

# 混着喂：材料 + 录屏一起当素材
.venv/bin/python slidecast.py run 材料目录/ 录屏.mp4 -d days/2026-12-03
# → days/2026-12-03/out.mp4   1920x1080 / 30fps / 带字幕
```

## 安装

依赖用 [uv](https://docs.astral.sh/uv/) 管理：`pyproject.toml` 声明直接依赖，
`uv.lock` 锁死整棵依赖树（60 个包），换机器 `uv sync` 就是同一套版本。

```bash
uv sync                                # 建 .venv 并装齐依赖
uv run python slidecast.py doctor      # 逐项自检
```

系统依赖（不是 pip 包，得单独装）：
`libreoffice`(soffice) / `poppler`(pdftoppm) / `ffmpeg` / 中文字体(`Noto Sans CJK SC`)。

日常命令前面加 `uv run` 即可，不用 activate；`uv run python` 等价于 `.venv/bin/python`：

```bash
uv run python slidecast.py run 材料.pdf --minutes 3
uv run python studio_server.py         # 网页版流水线
```

改依赖：编辑 `pyproject.toml` 后 `uv lock && uv sync`；临时加包用 `uv add <pkg>`（会同时更新
`pyproject.toml` 与 `uv.lock`）。需要纯文本清单时 `uv export --format requirements-txt`。

声音克隆要另装 `f5-tts`（6GB，CUDA 相关、需 Python 3.11），见下面「用我自己的声音」。

## 一条龙：网页版 studio

命令行之外还有个网页流水线，把「上传 → 选音色 → 出片 → 看成果」串起来：

```bash
.venv/bin/python studio_server.py          # http://127.0.0.1:8770
```

四步，全程不出这个页面：

1. **上传语料** —— 拖进 PDF/Word/PPT/Markdown/TXT/HTML/CSV/视频/音频（单文件 ≤ 2GB）
2. **选音色** —— 两个 tab：
   - *预置音色*：5 个 edge-tts 音色，30–60 秒出片
   - *克隆我的声音*：页面内嵌完整流程 —— 照着朗读稿录音（带计时器/电平表）→ 自动体检
     （时长/响度/真峰值/信噪比/语速 + 整改建议）→ 切成 8–12 秒候选片段 → 每段试听 →
     **合成一段和朗读稿不同的试听做 A/B 验收** → 点「像，就用这段」才落盘
3. **出片** —— 进度条 + 实时日志（`== 1/4` … `拍摄完成` 逐行回传），可中止
4. **成果验收** —— 页内播放 mp4（支持拖进度条）、下载 pptx / srt / deck.json、同配置重跑、删任务

### 从别的机器访问（本机是无头服务器时）

```bash
SLIDECAST_TOKEN=一个你自己定的口令 uv run python studio_server.py --host 0.0.0.0
```

- **绑非回环地址时强制令牌**：不给 `--token` / `SLIDECAST_TOKEN` 就当场生成一个并打印。
  用 `http://<内网IP>:8770/?t=<令牌>` 打开一次，服务会种 cookie，之后页面内的 fetch、
  `<video>`、下载链接都自动带上，前端不用改。也可以用请求头 `X-Token`。
- **本机来源免令牌**：`127.0.0.1` 来的请求一律放行（SSH 隧道那头就是 127.0.0.1），
  所以隧道用法和以前一样，不用带 token。
- 服务**没有用户系统**，令牌就是全部鉴权；别把它挂到公网，别把令牌贴进聊天记录或截图。

录音用的麦克风是**打开页面那台机器**的；浏览器只对 `localhost` 放行 `getUserMedia`。
所以：**挑音色、出片、看片、下载**走内网 IP 没问题；**要现场录音**就得
`ssh -N -L 8770:127.0.0.1:8770 you@<本机>` 后开 `http://localhost:8770`，
或者在那边浏览器把该地址加进 `unsafely-treat-insecure-origin-as-secure`。
已经有参考音频（`voices/refs/`）的话，内网 IP 直接选片段就行，不用录音。

| 接口 | 作用 |
|---|---|
| `POST /api/upload` | 原始字节 + `X-Filename`，建任务（`jobs/<id>/uploads/`） |
| `POST /api/url` | `{url}`，语料来自链接：只校验与登记，抓取留到出片时做一次 |
| `GET  /api/voices` | 预置音色 + 可用克隆参考（含时长/字数/语速） |
| `POST /api/jobs/<id>/start` | `{engine,voice,minutes,mode}` 或 `{engine:f5,ref,ref_text}` |
| `GET  /api/jobs/<id>?from=N` | 状态 + 进度 + 增量日志 |
| `GET  /api/jobs/<id>/out.mp4` | 成片，支持 Range |
| `DELETE /api/jobs/<id>` | 删任务和产物 |

同一时刻只跑一个渲染（`RUN_LOCK`），其余排队 —— f5 和 ffmpeg 都很吃资源。
每个任务的状态写进 `jobs/<id>/meta.json`：服务重启后已完成任务照常可看，
**在途任务标成「上次中断」并保留原配置**，不会悄悄退化成空任务。录音页在 `http://127.0.0.1:8770/record`。

## 流程

```
任一输入 ──ingest.py──> source.md ──author.py──> deck.json ──make_deck.py──> pptx
                                                              │
                            make_voice.py（edge-tts 逐页配音 + SRT）
                                                              │
                            make_video.py（PDF→PNG→按语音时长拼→烧字幕）──> out.mp4
```

| 文件 | 作用 |
|---|---|
| `slidecast.py` | CLI 总入口：`run` / `ingest` / `author` / `build` / `asr` / `doctor` |
| `ingest.py` | 任意输入 → `source.md`（pdf/docx/pptx/md/html/URL/**视频音频**） |
| `transcribe.py` | 视频/音频 → 文字稿（faster-whisper 本地，带时间轴 + SRT） |
| `author.py` | `source.md` → `deck.json`（LLM 重写 / 规则切分两种模式） |
| `make_deck.py` | `deck.json` → 16:9 PPT，`notes` 写进口播备注 |
| `make_voice.py` | 每页 notes → edge-tts 语音 + `timing.json` + `subs.srt` |
| `make_video.py` | PPT → PDF → 每页 1080p PNG → 按语音时长拼段 → 烧字幕 → mp4 |
| `studio_server.py` | 网页流水线：上传/选音色/出片/看成果，任务与进度管理 |
| `voice_api.py` | 声音准备接口（录音/体检/切片/试听/验收），studio 与录音服务共用同一份实现 |
| `recorder_server.py` | 只想要录音页时的独立入口（渲染逻辑全部来自 `voice_api.py`） |

## 两个关键开关

**`--mode`：谁来写讲稿**

| 模式 | 说明 |
|---|---|
| `script` | 纯规则：材料按小节切页，原文直接当口播稿。不联网、不需模型，永远可用 |
| `llm` | 调 LLM 改写成讲师口吻（真讲稿，质量差别很大） |
| `auto`（默认） | 有 LLM 就用 `llm`；LLM 写得太短就退回 `script` |

LLM 后端按顺序探测，设环境变量即可：

```bash
# OpenAI 兼容（DeepSeek / Moonshot / 本地 vLLM / ollama 的 /v1 都行）
export OPENAI_API_KEY=sk-xxx
export OPENAI_BASE_URL=https://api.deepseek.com/v1
export SLIDECAST_MODEL=deepseek-chat

# 或者直接用本地 ollama（需要先 ollama pull 一个对话模型）
export SLIDECAST_OLLAMA_MODEL=qwen3:8b

# 都没有？把提示词导出来自己喂给 Hermes / 任何模型
.venv/bin/python slidecast.py author -d days/x --dry-run   # → deck.json.prompt.md
```

**`--asr-model`：视频转文字用多大模型**

`tiny`（75MB，会议速记水平）< `small`（480MB，默认）< `medium`（1.5GB，中文准确率明显更好）。
CPU int8 跑 small ≈ 13 倍速（3 分钟视频约 15 秒），medium 约 4 倍速。

> ASR 稿**必须自己扫一眼**：small 在真实人声上会出现「环节→缓解」「握压→卧压」这类同音错字，
> 这些错字会进入 PPT 和口播稿。正式交之前换 `medium` 或手工改 `source.md`。

## 用我自己的声音（声音克隆）

默认音色是微软的预置音色，一听就是播音腔。换成你的声音，先录一段参考音频：

### 录音服务（推荐，浏览器里录）

```bash
.venv/bin/python recorder_server.py        # 只监听 127.0.0.1:8765
```

**麦克风连的是打开页面的那台机器**，不是服务器：浏览器用 `getUserMedia` 采集，再把音频字节 POST 过来，
服务端全程不碰音频硬件。所以没有采集设备的机器（比如 DGX Spark，只有 HDMI 输出）必须换一台录。

### 在另一台机器上录（MacBook / 手机）

关键：浏览器只把 `localhost` 当作安全上下文，**局域网 IP 走 http 会直接拒绝麦克风**（不给弹窗）。
最省事的解法不是配证书，而是 SSH 隧道 —— 让对端浏览器以为自己在访问 localhost：

```bash
# 在 MacBook 上执行，保持这个终端别关
ssh -N -L 8765:127.0.0.1:8765 you@<your-lan-ip>

# 然后在 MacBook 浏览器打开（注意是 localhost，不是 IP）
open http://localhost:8765
```

零证书、零警告，Mac 的麦克风正常可用。

替代方案（不想开终端时）：

| 办法 | 说明 |
|---|---|
| Chrome 开关 | `chrome://flags/#unsafely-treat-insecure-origin-as-secure` 里加 `http://<your-lan-ip>:8765`，重启后直连也能用麦克风（仅本机生效） |
| 手机/系统录音机 | 录完把文件拷过来，用页面里「已经有录音了？直接上传」或 `voice_sample.py` 直接跑，不依赖浏览器权限 |

打开页面你会看到：朗读稿（左右对照着念）、计时器、电平表、录音/停止/重录、以及"已有录音就上传"。
录完点停止，服务端立刻返回体检结果（时长/响度/真峰值/信噪比/语速 + 不达标的具体建议），
点"切成克隆参考片段"会跑本地 ASR，切出 2–3 段候选，每段都能试听。

### 试听验收（决定用不用这段）

点某段候选的「用这段出片」不会立刻落盘，而是**先用它合成一段试听**再让你判断：

1. 服务端调 f5，用选中的片段当参考，念一段**和朗读稿完全不同**的文本（含数字、分句，专挑吃字的地方）
2. 页面并排给出两个播放器：「参考原声」/「合成结果」，附试听时长、合成耗时、引擎、参考文件名
3. 听够了点「✅ 像，就用这段」→ 写 `voices/CHOICE.json`（含 `accepted_at` 和试听文件路径）并给出出片命令
   点「❌ 不像，换一段」→ 收起面板回候选列表，换参考或重录

同一段参考 + 同一试听文本只合成一次（`voices/samples/` 里按哈希缓存），第二次点开是 0 秒。

实测：95 字试听文本 → 20.26s 音频、首次 28.4s、命中缓存 0.0s；把合成结果再喂给 ASR，
还原出 `这月的转化率是12.8% 比上个月提高了三个百分点`，说明数字和分句没糊。

页面里的录音**只存在本机** `voices/takes/`，服务不加鉴权、也不做 TLS，默认只听 127.0.0.1——
需要别的机器访问就走 SSH 隧道，不要把 8765 直接暴露到公网。

### 命令行等价流程

```bash
# 1. 照 voices/朗读稿.md 录 30–60 秒（手机录音就行），存成 voices/me-original.m4a
# 2. 体检 + 归一化：量时长/响度/信噪比/削波，不达标直接告诉你重录
.venv/bin/python voice_sample.py voices/me-original.m4a --ref-text voices/ref.txt

# 3. 切成克隆模型要的 8–12 秒参考片段（自动配上逐字稿）
.venv/bin/python ref_cutter.py voices/me.wav --script voices/ref.txt
#    → voices/refs/clip01.wav + clip01.txt ... 并告诉你推荐用哪段

# 4. 用克隆音色出片
.venv/bin/python slidecast.py run 材料.pdf --minutes 3 \
    --engine f5 --ref voices/refs/clip01.wav --ref-text-file voices/refs/clip01.txt
```

> **第 3 步别省**。实测：喂 35 秒音频配 158 字全文，模型按错误的语速估时长，
> 成片 3 秒读完 56 个字、ASR 完全还原不出来；换成自动切出的 9.7 秒片段后，
> 同样文本转出来 ASR 逐字还原正确、基频 130.6Hz 对参考 132.2Hz、频谱包络相似度 0.995
> （对照组换成女声是 242Hz / 0.651）。

三个引擎（`--engine`）：

| 引擎 | 说明 | 需要什么 |
|---|---|---|
| `edge`（默认） | 预置音色，免费、秒出 | 无 |
| `f5` | 本地 F5-TTS 零样本克隆，跑在 `.venv-tts` 里 | 30s 参考音频 + 对应文字；模型首次自动下载 |
| `http` | 远程克隆服务，兼容 GPT-SoVITS 的 `api_v2` 协议 | `--tts-url http://127.0.0.1:9880` + 服务端已加载你的音色 |

相关文件：`recorder_server.py`（HTTP 服务）、`web/recorder.html`（页面）、
`voice_sample.py`（体检）、`ref_cutter.py`（切片段）、`voices/朗读稿.md`（录音稿）。

**`f5` 装法**（独立 venv，不污染主环境）：

```bash
uv venv .venv-tts --python 3.11
uv pip install --python .venv-tts/bin/python f5-tts
```

**`http` 用 GPT-SoVITS**（国内最常用的克隆方案，微调后更像）：

```bash
# GPT-SoVITS 侧：python api_v2.py -a 127.0.0.1 -p 9880 -c GPT_SoVITS/configs/tts_infer.yaml
.venv/bin/python slidecast.py run 材料.pdf --engine http \
    --tts-url http://127.0.0.1:9880 --ref voices/me.wav --ref-text-file voices/ref.txt
```

参考音频的硬要求（`voice_sample.py` 会逐项检查）：

| 项 | 目标 | 为什么 |
|---|---|---|
| 总时长 | 30–60 秒 | 够 `ref_cutter.py` 切出 2–3 段候选 |
| 单段片段 | 8–12 秒 | 零样本克隆只吃这个长度；超长会被截断导致语速错乱 |
| 信噪比 | > 18 dB | 噪声会被一起克隆进去，成片一直"沙沙" |
| 峰值 | < -1 dBTP | 削波破音会变成永久性失真 |
| 响度 | 拉到 -20 LUFS | 太小模型会放大底噪 |
| 内容 | 与 `ref.txt` 逐字一致 | 对不上会导致漏字、串词 |

**验一下像不像**（不用耳朵也能判断一半）：把克隆出来的音频再转回文字，看是不是原文。

```bash
.venv/bin/python transcribe.py days/x/build/audio/slide-02-f5-clip01.wav --outdir /tmp/chk
cat /tmp/chk/transcript.txt      # 和这页 notes 对一下：糊了/漏字=参考片段没选好
```

> **合规**：克隆自己的声音没问题，别克隆同事、讲师或任何第三方录音。公司若明确要求
> "本人出镜讲解"，合成语音仍属代录——稳妥做法是拿成片当提词器自己录一遍。

## URL 输入（命令行可用，网页入口未做）

`ingest.py` 现在能直接吃 URL：文档直链复用现有解析器，普通网页用 `trafilatura` 抽正文，
视频站走 `yt-dlp`（人工字幕 > 自动字幕 > 音频走 ASR）。

```bash
uv run python ingest.py https://arxiv.org/pdf/1706.03762v7 -o source.md   # 39.6k 字
uv run python ingest.py "https://www.bilibili.com/video/BV17A411C7Nt"      # 无字幕 → ASR 1.9k 字
uv run python fetch_url.py https://example.com/article -o art.md           # 只抽正文看看
```

安全默认：只放行 http/https，拒绝内网/回环/链路本地地址（含云元数据 `169.254.169.254`），
**每次 302 都重新校验**；单文件 2GB / 120s 上限。内网站点用白名单：

```bash
SLIDECAST_URL_ALLOW=wiki.corp.local,198.51.100.50 uv run python ingest.py http://wiki.corp.local/page
```

**YouTube 必须先给 cookies**：`Sign in to confirm you're not a bot`，把导出的 cookies.txt 放到
`cookies/youtube.txt`（已 gitignore）。B 站匿名可用，但字幕通常拿不到 —— 会走音频 ASR。

实测数据、arXiv 专项结论、剩余阶段（网页入口、arXiv 语言感知）见
[`docs/url-and-arxiv.md`](docs/url-and-arxiv.md)；踩过的坑见 [`docs/pitfalls.md`](docs/pitfalls.md)。

## 常用参数

```bash
--minutes 5                    # 目标时长（决定页数和口播字数）
--voice zh-CN-YunxiNeural      # 男声；女声 zh-CN-XiaoxiaoNeural；新闻腔 zh-CN-YunyangNeural
--rate=-4%                     # 语速（注意等号，argparse 会把 "-4%" 当选项）
--no-subs                      # 不烧字幕
--skip-voice                   # 只改版式，复用已有语音
--pip 我的照片.png             # 右下角小窗（见风险提示）
-d days/2026-12-03             # 工作目录，默认 days/<今天>
.venv/bin/python slidecast.py doctor    # 环境自检
```

## 目录

```
days/2026-12-03/
  materials/          # 你把原始材料丢这
  source.md           # ingest 产出（统一文本）
  deck.json           # author 产出（可手工改，改完 build 即可）
  deck.pptx
  build/              # audio/ timing.json subs.srt asr/ video/
  out.mp4
```

## deck.json 结构

```json
{"title":"Day 3 xxx","subtitle":"副标题","footer":"页脚",
 "slides":[
   {"type":"cover","subtitle":"多行副标题\n汇报人：xxx"},
   {"type":"section","kicker":"PART 01","title":"一、xxx","notes":"口播稿"},
   {"type":"bullets","kicker":"PART 01","title":"标题","bullets":["要点",{"text":"子要点","level":1}],"notes":"口播稿"},
   {"type":"statement","big":"「一句结论」","sub":"补充一行","notes":"口播稿"}
 ]}
```

**每页 `notes` 就是口播稿**（唯一真相来源，别放旁挂文件）。没 notes 的页会静音 1.2 秒。

## 时长怎么控

中文 TTS 约 4.6 字/秒（`--rate=-4%`）。

| 要求 | 口播总字数 | 页数 |
|---|---|---|
| 3 分钟 | ~800 字 | 5–7 |
| 5 分钟 | ~1350 字 | 7–9 |
| 8 分钟 | ~2200 字 | 10–12 |

材料不够长时 `author.py` 会警告「撑不满 X 分钟」——别指望它凭空补内容。

## 风险提示

- **字幕时间轴是按字数比例估算的**，不是强制对齐；语速慢的句子字幕会略超前。
- **`script` 模式的标题是切分出来的**：材料本身没有小节标题（典型如 ASR 稿）时，标题会取第一句，
  可能比较随机。要像样的讲稿就上 `llm` 模式，或手工在 `source.md` 里加 `## 小节标题`。
- **`--pip` 贴静态人像一眼假**（人不眨眼）。屏幕共享型视频本来就没有人像。
- **如果公司明确要求"本人出镜讲解"，合成视频属于代录**。稳妥用法：拿 `out.mp4` 当提词器和
  排版底稿自己录一遍（10 分钟），或者交合成版但内容你确实过了一遍。
