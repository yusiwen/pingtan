# URL 语料与 arXiv 支持：实测结论与实现方案

> 状态：**阶段 1、2 已实现**（`fetch_url.py` / `fetch_video.py`，2026-12 实测通过）；
> 阶段 3（前端入口）、阶段 4（arXiv 语言感知）未做。
> 实测环境：`yt-dlp 2026.11.23`、`trafilatura 2.4.0`、`pymupdf 2.2`、`faster-whisper 1.2.1`，
> 外网直连（无代理变量），B 站 / arXiv / 公众号均可访问。

## 0. 结论摘要

| 输入类型 | 现状 | 目标 |
|---|---|---|
| PDF / Word / PPT 直链 | 崩（二进制乱码灌进流水线） | 下载 → 复用 `from_pdf` 等 |
| 普通文章页 | 差（正则去标签，噪声 3 倍） | `trafilatura` 抽正文 |
| B 站视频 | 崩（gzip 未解码） | `yt-dlp`：字幕优先，音频 ASR 兜底 |
| YouTube 视频 | 崩 | 同上，但**必须先给 cookies** |
| arXiv 论文 | 崩（当前）→ 提取可通、作者链路废 | 见 §3 分三层处理 |
| 登录墙 / SPA | 崩 | 明确报错，不硬爬 |

## 1. 现状实测：四类输入三崩

`ingest.py:from_url` 只有 6 行 —— `urllib` 抓取 + 正则去标签，把所有 URL 一律当 HTML 处理。

| 输入 | 实测结果 | 根因 |
|---|---|---|
| `arxiv.org/pdf/1706.03762` | **1,049,834 字符二进制**，开头 `%PDF-1.5 … stream xڵZK…` | 不看 `Content-Type` |
| YouTube `watch?v=…` | **330 字符**，全是 `About Press Copyright` | JS 渲染，HTML 里没有正文 |
| B 站 `video/BV1GJ411x7h7` | **23,056 字节 gzip 未解码**，全是 `\x1f\x8b…` | 不处理 `Content-Encoding` |
| arXiv `abs/…`（静态页） | 6,207 字符，绝大部分是导航空白 | 正则去标签 ≠ 抽正文 |

正文抽取质量对比（同一篇博客页面，阮一峰 weekly 287）：

| 方法 | 总字符 | 中文字 | 连续空行 |
|---|---|---|---|
| 现有正则 | 19,500 | 8,078 | 1,210 |
| `trafilatura` | **6,038** | 4,065 | **0** |

差 3 倍是因为正则把侧边栏里几十篇其他文章的标题也当正文了。

## 2. 视频站实测

| 站点 | 元数据 | 字幕 | 音频下载 |
|---|---|---|---|
| **B 站** | ✅ 匿名可用（`BV1GJ411x7h7` → `Never Gonna Give You Up`, 212.4s） | ⚠️ `x/player/v2` 匿名返回 `subtitle: {subtitles: []}`；有 CC/AI 字幕的多需登录 cookie | ✅ `-F` 列出 avc1/hev1/av01 多档 |
| **YouTube** | ❌ `ERROR: Sign in to confirm you're not a bot…` | ❌ 同上 | ❌ 同上 |

结论：**字幕优先、音频 ASR 兜底**。字幕自带时间轴且准确，比 ASR 又快又准；YouTube 必须
`--cookies cookies/youtube.txt` 才能用，不能靠 `player_client` 参数硬顶（时好时坏）。

## 3. arXiv 专项

### 3.1 内容抽取：四条通道都通（实测数据）

| 通道 | 实测 | 适用 |
|---|---|---|
| `arxiv.org/pdf/<id>v<N>` → `from_pdf` | 39,609 字符 / 5,502 词，带 `[p.1]` 页码 | 首选 |
| 双栏论文 `1512.03385`（ResNet, IEEE 两栏） | 59,512 字符 / 9,817 词，**阅读顺序正确** | 不用特别处理 |
| `export.arxiv.org/api/query?id_list=<id>` | 标题 / 8 位作者 / 1,136 字符摘要，Atom XML，免费无 key | 封面页、概述片 |
| `arxiv.org/abs/<id>` → trafilatura | 3,096 字符 | 只要摘要 |
| `ar5iv.labs.arxiv.org/html/<id>` → trafilatura | 37,103 字符 / 4,773 词，公式为 MathML | **数学重的论文**优先 |

两个坑：
1. **参考文献占后 24%** —— Attention 从第 30,201 字符起是 `References`（全长 39,609）。不裁掉就会把文献列表念出来。裁切规则：`text.find("References")`，取前半；双栏论文注意 `REFERENCES` 全大写变体。
2. **图注污染** —— ResNet 第 2 页开头是 `identity weight layer weight layer relu relu F(x)+x`。量小，但要在分页时过滤独立成行的短标签。

### 3.2 作者链路：现在会出废片

拿去掉参考文献的 30,201 字符跑 `author.py --minutes 5 --mode script`：

```
→ 10 页 / 口播 13083 字 ≈ 47.4 分钟  [script(规则)]

[cover  ] 大家好，今天这节的内容是Attention Is All You Need。我会用大约5分钟…
[bullets] 'Provided proper attr'   notes 7375 字符 / 1054 词   ← 一页 9 分钟
[bullets] '5'                      notes 4679 字符 / 732 词
[bullets] '5 · 1020'               notes 8 字符 / 2 词          ← 垃圾标题
```

四个具体缺陷（都在 `author.py` 里）：

1. **断句只认中文标点** —— `chunk(body, 110, 190)` 按 `。！？；` 切，英文 `.` 不在其中 → 整页不切，7,375 字符进一页
2. **标题提取失效** —— 结果 `Provided proper attr` / `5` / `MoE [32]`
3. **中文模板硬编码** —— 封面词、插页词（"这里我想停一下"）是中文句子，混在英文正文里
4. **时长估算错 2.7 倍** —— `CHARS_PER_SEC = 4.6`（中文经验值）拿去算英文字符：声称 47.4 分钟，实际英文约 17 分钟

### 3.3 声音：中文音色能念英文

| 组合 | 时长（同一句英文） | 速度 |
|---|---|---|
| `zh-CN-YunxiNeural` | 12.48s | 1.84 词/秒 |
| `en-US-GuyNeural` | 11.42s | 2.01 词/秒 |
| `en-US-AriaNeural` | 12.00s | 1.92 词/秒 |

只差 9% —— 会念，但口音重、术语读法不可控。英文讲解必须换 `en-US-*` 音色。

## 4. 设计：URL 分流

```
URL 进来
 ├─ 0. 安全闸门
 │     · 只放行 http/https；解析 DNS 后拒绝回环/内网/链路本地
 │       （127/8, 10/8, 172.16/12, 192.168/16, 169.254.169.254, ::1, fc00::/7）
 │     · 白名单例外（见 §7 内网场景）
 │     · 每次 301/302 跳转后重新校验，≤5 跳；单文件 ≤2GB；总超时 120s
 ├─ 1. 探测：GET + Range: bytes=0-2047，看 Content-Type 与域名表
 │
 ├─ A. 文档直链（pdf/docx/pptx/txt/md/csv）
 │      → 流式下载到 cache/url/<sha1>/ → 复用 from_pdf/from_docx/from_pptx
 ├─ B. 视频站（域名表命中，或 yt-dlp 探测成功）
 │      → yt-dlp --list-subs
 │         ├─ 人工字幕 → 取（vtt → 纯文本，保留时间轴）
 │         ├─ 仅自动字幕 → 取，日志标注"机器字幕可能有错"
 │         └─ 无字幕 → -f bestaudio → 音频 → transcribe.py
 ├─ C. 普通网页 → trafilatura.extract()
 │      → 正文 <200 字 → 回退 readability/正则 → 仍不行就报错
 └─ D. 登录墙 / SPA → 报错并引导："抓不到正文，请贴 PDF 或纯文本"
```

**不做什么**：不默认上 headless 浏览器。Playwright 要 ~200MB Chromium、每页 3–10 秒，
而且反爬系统专门针对它；只覆盖 D 类，等真的需要时作为最后兜底再加。

### 4.1 工程细节（容易被跳过但要写）

- **缓存**：`cache/url/<sha1(URL)>/raw`，重跑不重复下载（B 站 3.5 分钟视频音频约 9MB）
- **进度**：现有进度只有 `== 1/4` 粒度，下载/转写要单独上报（`已下载 4.2MB/9.1MB`、`转写 12/47 句`）
- **错误可读**：把 `Sign in to confirm you're not a bot` 映射成
  "YouTube 需要 cookies，把你的 cookies.txt 放到 `cookies/youtube.txt`"，不原样甩栈
- **限流**：同域名并发 ≤1、跨站串行，避免被判爬虫
- **合规**：只处理用户有权限的材料；arXiv 内部培训讲解要在封面标「标题+作者+arXiv ID」

## 4.2 落地时踩到的新事实（实测）

1. **代理 fake-ip 会让 SSRF 闸门误杀一切**：本机代理 TUN 把 `arxiv.org` 解析成
   `198.18.6.74`，用 `ipaddress.is_private` 判断 → 所有公网域名被拒。
   改为显式黑名单（回环/RFC1918/链路本地/CGNAT/保留段），`198.18.0.0/15` 放行 ——
   它在本机不可路由，连出去仍要经代理，不会多出内网入口。
2. **`urlopen` 默认自己跟 302**：不关掉的话"每跳重新校验"形同虚设，实测一个 302 指向
   `169.254.169.254` 会真的去连云元数据（15 秒超时后才失败）。
   必须用 `build_opener(_StopRedirect)` 并自己循环跳转。
3. **`head[:2] == b"PK\x03\x04"` 永远为假**（2 字节比 4 字节），导致 docx/pptx 从未被识别过。
   同类坑：所有 magic bytes 比较都要先截到正确长度。
4. **滚动式自动字幕要按"前缀包含 + 尾部重叠"去重**，只删完全相同的行会把同一句拼两遍；
   英文去重后单词之间还要补空格（`attentioninstead`）。
5. **`raw.part` 会被缓存误命中**（`startswith("raw.")`），半截文件当成有效结果返回。

## 5. 实现计划

四个阶段各一次提交，每阶段有可验证的验收标准。

### 阶段 1：URL 分流 + 正文抽取（已完成）

改动：`ingest.py`（`from_url` 改为调 `fetch_url`，解析复用原后缀分派）、新文件 `fetch_url.py`

- [x] 类型判定：magic bytes 优先（`%PDF`、`PK\x03\x04` 再查 zip 内部目录判 docx/pptx/xlsx、
      `RIFF..WAVE`、`ID3`、`fLaC`、`OggS`、`ftyp`），其次 `Content-Type`，最后 URL 后缀
- [x] gzip/deflate 解码（br 明确报错，未装 brotli）
- [x] `trafilatura` 抽正文，<200 字回退正则（`ingest.from_html`）
- [x] 安全闸门：http(s) only、DNS 后查黑名单、**逐跳重校验**、≤5 跳、2GB、120s
- [x] `workdir/url/<sha1[16]>/raw.<ext>` 缓存，先写 `.part` 再改名
- [x] 实测：arXiv PDF 39,628 字 / 博客 6,038 字（正则 19,500）/ gzip 420 字节正确解码
- [x] 攻击面：`127.0.0.1`、`localhost`、`<your-lan-ip>`、`169.254.169.254`、`file://`、`ftp://` 全部拒绝

**验收**：`arxiv.org/abs/1706.03762` → 3,096 字符干净正文；`arxiv.org/pdf/1706.03762v7`
→ 39,609 字符；任一博客页中文占比 >60% 且空行 <20；`http://127.0.0.1:8770/` 被拒。

### 阶段 2：视频站（已完成）

改动：新文件 `fetch_video.py`（yt-dlp 封装）、`ingest.py` 接入

- [x] 字幕优先（人工 > 自动，语言偏好 zh-Hans>zh>en），VTT → 纯文本
- [x] 无字幕走 `-f bestaudio` + `--extract-audio` + 现有 `transcribe.py`
- [x] yt-dlp 错误映射（bot 检测 / 私有视频 / 不存在 / 403 / 不支持的地址）
- [x] `cookies/<站点>.txt` 约定，`.gitignore` 已忽略 `cookies/`
- [x] 缓存按 `workdir/url/<sha1>/video/` 分目录（同一天两个视频不会互相覆盖）
- [x] 实测：B 站 `BV17A411C7Nt`（157s）无字幕 → ASR 99 句 / 1,894 字；
      `BV1GJ411x7h7` 是纯音乐 MV → ASR 0 句，正确报"没转出任何句子"
- [ ] 下载/转写进度回调（当前只在开始/结束打日志，百分比未上报）
- [x] 观察：B 站匿名**拿不到字幕**（搜 12 个样本，`player/v2` 全返回 `subtitles: []`）

**验收**：B 站 `BV1GJ411x7h7` 无字幕 → 走 ASR 出逐字稿；给上 cookies 后 YouTube 能取元数据；
无 cookies 时报错文案指向 `cookies/youtube.txt`。

### 阶段 3：网页入口（已完成，v1）

改动：`web/studio.html`、`studio_server.py`（`POST /api/url`）

- [x] 第 1 步加 URL 输入框 + 「导入」按钮（回车也能提交）；单条，多行暂未做
- [x] 校验失败（内网/坏协议/空）直接在输入框下显示可读原因，不建任务
- [x] 成功后跳到第 2 步，文件卡显示域名 + 任务号
- [x] 下载/转写进度走流水线日志：`[URL]`→8%、`[字幕]/[音频]/[视频]`→12%、
      `→ source.md`→18%，随后接原有的 40/70/84/100
- [x] 实测：arXiv abs 链接 → 全流程出片 4:00 / 5.6MB / 75s 总耗时
- [ ] 多行批量导入、下载百分比（yt-dlp 的 `[download] 45%` 还没解析）

**验收**：页面粘贴 B 站链接 → 进度显示下载 → 出片 → 成果页，全程不碰命令行。

### 阶段 4：arXiv 专项（1 天）

改动：`ingest.py`（arXiv ID 识别 + References 裁切）、`author.py`（语言感知）

- [ ] 识别 `arxiv.org/{abs,pdf}/<id>` 与裸 ID（`1706.03762`），走 API 取元数据
- [ ] `References`/`REFERENCES` 裁切，图注短行过滤
- [ ] 数学重的论文优先 ar5iv HTML
- [ ] **`author.py` 语言感知**：`CHARS_PER_SEC=4.6` 只对中文，英文按 2.0 词/秒；断句加 `. ! ?`；标题取 `1 Introduction` 类小节名；封面/插页模板分中英两套
- [ ] 英文默认音色 `en-US-AriaNeural`，字幕字体不需要 CJK

**验收**：一篇双栏论文（ResNet）→ 页数 5–9、每页 notes 110–190 英文词、标题是小节名、
时长估算误差 <15%；播放成片是英文口播+英文字幕，不是中英混杂。

## 6. 中文讲解片怎么办（LLM 缺口）

`author.py --mode llm` 的 prompt 本来就是"写成中文课堂汇报讲稿"，缺的只是后端：

1. **OpenAI 兼容 endpoint** —— `OPENAI_API_KEY` + `OPENAI_BASE_URL`，脚本已支持，配上即用
2. **本地 ollama** —— 当前被代理 TUN 的 fake-ip（`198.18.6.136`）挡住，报
   `redirect target not allowed`；要么绕开 TUN，要么换 endpoint
3. **人工/AI 代写 deck.json** —— 零配置，质量最高：读 PDF → 直接产出中文 `deck.json` → 只跑 `build`

实现阶段 4 时，若 1/2 仍不可用，就把 3 固化成文档流程（写进 README 的"没有 LLM 时怎么做"）。

## 7. 未决问题

- **内网 vs 公网**：若语料主要来自 Confluence / 飞书 / Notion，SSRF 闸门会挡住自己的内网 Wiki，
  需要"白名单放行指定内网域名"；且这些多是 SPA + 登录态，优先级会反过来（先做 cookie 注入和白名单）
- **cookies 怎么给**：上传口 / 服务器目录 / `--cookies-from-browser`（服务器无浏览器，不适用）
- **时长的硬控制**：`--minutes` 在 `script` 模式下不截断内容（传 2 分钟出 1:56，传 1 分钟出 2:13），
  要真控时长得让作者支持"按目标时长删减"
- **YouTube 兜底**：cookies 也有失效周期，要不要做"过期自动提示重新导出"

## 8. 复现本文实测的方法

```bash
# 1) 现有 from_url 的崩法
.venv/bin/python -c "
import sys; sys.path.insert(0,'.')
from ingest import from_url
for u in ['https://arxiv.org/pdf/1706.03762',
          'https://www.youtube.com/watch?v=jNQXAC9IVRw',
          'https://www.bilibili.com/video/BV1GJ411x7h7']:
    t = from_url(u); print(u, len(t), repr(t[:60]))
"

# 2) 正文抽取对比
.venv/bin/python -c "
import urllib.request, trafilatura, sys; sys.path.insert(0,'.')
from ingest import from_html
h = urllib.request.urlopen('https://www.ruanyifeng.com/blog/2024/01/weekly-issue-287.html').read().decode()
print('正则', len(from_html(h))); print('trafilatura', len(trafilatura.extract(h) or ''))
"

# 3) 视频站能力
.venv/bin/yt-dlp --skip-download --print "%(title)s|%(duration)ss|%(subtitles.keys)s" \
    "https://www.bilibili.com/video/BV1GJ411x7h7"
.venv/bin/yt-dlp --skip-download --print "%(title)s" \
    "https://www.youtube.com/watch?v=jNQXAC9IVRw"   # → bot 检测

# 4) arXiv 作者链路废片
curl -sL -o /tmp/a.pdf "https://arxiv.org/pdf/1706.03762v7"
.venv/bin/python -c "
import sys; sys.path.insert(0,'.')
from ingest import from_pdf
t = from_pdf('/tmp/a.pdf'); i = t.find('References')
open('/tmp/a.md','w').write(t[:i])
"
.venv/bin/python author.py /tmp/a.md --minutes 5 --mode script -o /tmp/a-deck.json
```
