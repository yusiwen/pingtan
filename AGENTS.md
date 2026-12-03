# AGENTS.md

本文件只写**规则**。事实、数据、设计、历史结论都在 `docs/` 与 `README.md` 里 —— 需要时按下表去查。
不要把事实抄回这里：一条解释"为什么"的实测表在这里会随代码过期，而规则不会。

## 去哪里查什么

| 你想知道 | 去查 |
|---|---|
| 能干什么、完整跑法、有哪些开关、时长怎么控 | `README.md` §流程 §两个关键开关 §常用参数 §时长怎么控 |
| 安装、系统依赖（soffice/poppler/ffmpeg/中文字体） | `README.md` §安装 |
| 目录布局、每个产物谁写谁读、参考音频的硬门槛 | `docs/artifacts.md` |
| 网页服务的路由、任务状态机、并发与重启恢复、`meta.json` 字段 | `docs/studio-api.md` |
| URL 语料 / arXiv 支持的现状、实测数据、四阶段计划与验收标准 | `docs/url-and-arxiv.md` |
| 踩过的坑（参数 / ffmpeg / pptx / ASR / HTTP / jsdom） | `docs/pitfalls.md` |
| `deck.json` 结构、每页字段 | `README.md` §deck.json 结构 |
| 依赖与锁定版本 | `pyproject.toml`、`uv.lock` |
| 对外交付的诚信边界 | `README.md` §风险提示 + 本文件「红线」 |

代码即事实：行为有疑问直接读 `ingest.py` / `author.py` / `make_deck.py` / `make_voice.py` /
`make_video.py` / `studio_server.py` / `voice_api.py`，不要靠推断。

## 环境

- 依赖一律用 uv：`uv sync` 装、`uv run python ...` 跑、`uv add <pkg>` 加。不要 `pip install` 到
  `.venv`，不要新写 `requirements.txt`（清单的唯一来源是 `pyproject.toml` + `uv.lock`）。
- 主环境固定 Python 3.12，不要改。`f5-tts` 需要 3.11 + CUDA，只能待在自己的 `.venv-tts`，
  不并入主依赖 —— 并进来会让主环境装不上。
- 临时文件与测试产物写 `$TMPDIR`（scratch），不要落到仓库里，也不要依赖 `/tmp` 长期存在。

## 改代码

- 改之前先读那个模块，并复用其中的函数。不要重写 `make_video.py` 的 ffmpeg 图，也不要另起一套
  抽文本逻辑 —— 这套图里有大量"参数必须一致"的约束，重写几乎必然引入音画不同步。
- 口播文本只有一个来源：`deck.json` 的 `notes`。不要引入旁路旁白文件，否则改稿会两边分叉。
- 新增模块才建新文件，并在 `README.md` §流程 的模块表补一行；否则一律加进现有模块。
- 前端（`web/*.html`）保持零构建：纯静态 HTML/CSS/JS，不引 CDN、不引包管理器。
- 服务端处理请求时，body **只读一次**（`/api/upload` 走流式，不进内存）——读第二次会挂在等新字节上。

## 验证门槛

按改动面选，但**每次至少过前两项**：

1. 语法：`uv run python -c "import ast;ast.parse(open('<文件>').read())"`
2. 自检：`uv run python slidecast.py doctor`
3. 碰流水线：端到端跑一次
   `uv run python slidecast.py run days/demo/text-课程文案.md -d <临时目录> --minutes 1 --mode script`，
   再用 `ffprobe` 核对时长与分辨率
4. 碰服务：先 `ss -ltn | grep <port>` 确认端口占用，再用 `curl` 覆盖改动涉及的路由，**包括 400/404 分支**
5. 碰前端：用 jsdom 加载 `web/*.html` 断言 DOM，或做自包含快照

跑不了或没跑，就在交付时明说"这项没验证"。含糊过去比不跑更糟。

## 红线

- **合成不等于实录**：任何交付都要说明音频是 TTS 合成、视频是拼接的，不能暗示是本人录制。
  公司若要求"本人出镜讲解"，要说清合成语音属代录，稳妥做法是拿成片当提词器自己录一遍。
- **只克隆用户自己的声音**。不接受克隆同事、讲师或第三方录音的请求。
- **隐私目录不进 git**：`voices/` 下的录音与克隆产物、`days/*/materials/`、`jobs/` 一律不入库。
  提交前必须看 `git status`，看到这些路径就停下。
- **默认监听 `127.0.0.1`，不带令牌**；要绑 `0.0.0.0` 必须同时给令牌（`--token` 或
  `SLIDECAST_TOKEN`，`main()` 里自动生成），且非回环来源一律校验 —— 不加令牌就对外监听等于
  把 `voices/` 里的录音和任意上传/渲染接口交给整段网络。
- 绑 `0.0.0.0` 也**不要挂公网**：没有用户体系，令牌是唯一凭据。远程日常访问仍优先 SSH 隧道
  （源地址 127.0.0.1，免令牌）；不要加 HTTPS，浏览器只把 `localhost` 当安全上下文，证书解决不了
  `getUserMedia` 被拒的问题。
- 所有出站抓取都走 `fetch_url.fetch_to_file()`，不要在任何地方直接 `urllib.request.urlopen`：
  它会自动跟随 302，绕过逐跳的 SSRF 校验（一个 302 就能打到 `169.254.169.254`）。
- 只处理用户有权限的材料；论文类语料要在封面标注出处（标题 / 作者 / arXiv ID）。

## 服务与进程

- 杀服务用 `kill <pid>`。不要 `pkill -f "<script>.py --port N"` —— 它会匹配到执行它的那条 shell 自己。
- 起服务前先 `ss -ltn | grep <port>` 确认旧实例已退出；改完代码必须重启再验证，
  不能只凭"新实例已启动"的日志。
- 需要长期运行的服务用持久化后台进程启动，不要放在会话里让它随会话被清理。

## 提交

- 提交信息用中文，说清**改了什么、为什么**；一次提交一件事。
- 不留调试残留：临时脚本、测试 job、测试用 `days/<名字>` 要么删掉，要么确认已在 `.gitignore` 里。
- 不提交密钥、cookies、token；不 force push。

## 文档维护

- 新的事实 / 实测数据 → 写进 `docs/` 对应文档，并注明适用条件（版本、环境）。
- 新的"必须这样做 / 不能那样做" → 写进本文件，一条一句、可被 diff 违反，并带一句理由。
- 同一事实只允许存在一处：已有就链接到它的章节，不要复制。本文件超过 ~120 行就该拆 ——
  把成段事实挪进 `docs/`，只留规则与指针。
