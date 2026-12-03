# 已知坑（现象 → 原因 → 做法）

都是实际踩过的。遇到相同现象先看这里，别重新试错。

## 命令行与参数

| 现象 | 原因 | 做法 |
|---|---|---|
| `argparse` 报 `unrecognized arguments: -4%` | `-4%` 以 `-` 开头被当成选项 | 负数百分比一律用等号：`--rate=-4%` |
| f5 推理跑到最后 `TypeError: No format specified … '/tmp/x'` | `soundfile` 靠扩展名判断格式，`--output_file` 传了无扩展名的 stem | 传 `name.wav`，不传 `name` |
| 换了音色但时长/声音没变 | 缓存音频按 slide 序号命名，旧 wav 被复用 | 缓存名带上引擎与参考片段：`slide-03-f5-clip01.wav` |
| `ollama pull` 卡住，日志 `redirect target not allowed` | 代理 TUN 把域名解析到 fake-ip（`198.18.x`），ollama 拒绝非公网地址 | 绕开 TUN，或改用 OpenAI 兼容 endpoint；别反复重试 |

## ffmpeg / 视频

| 现象 | 原因 | 做法 |
|---|---|---|
| `ffprobe` 读到空字符串、`could not convert string to float` | 用 `cwd=work` 调 ffmpeg 时，`dest.name` 输出落到了 `work/` 里 | 输出路径一律绝对路径；只有**滤镜参数**才用 cwd 相对名 |
| `subtitles=` 滤镜报找不到文件（路径含 `:` 或 `,`） | 冒号逗号是滤镜语法分隔符 | 把 srt 拷到 ffmpeg 工作目录，用裸文件名引用 |
| 分段视频永远不结束 | `apad` 会无限填充 | 配 `-t (音频时长 + 前后留白)` 截断 |
| concat 后音画不同步 / 文件损坏 | 各段编码参数不一致 | 每段用同一套 codec/crf/fps/采样率/声道，再 `-c copy` 拼接 |
| 字幕位置正确但字宽不对 | 144 dpi 只对 16:9 的 13.333 in 精确 | 其它页面尺寸用 `pdftoppm -scale-to-x 1920 -scale-to-y 1080` |

## PPT 与字体

| 现象 | 原因 | 做法 |
|---|---|---|
| 中文没有用指定字体 | `python-pptx` 只设置 `<a:latin>` | 含 CJK 的 run 要补 `a:ea`（和 `a:cs`）`<typeface>` |
| 字幕渲染成方块 | 缺 CJK 字体 | 装 `fonts-noto-cjk`，`fc-list :lang=zh` 应有几十个面 |

## ASR

| 现象 | 原因 | 做法 |
|---|---|---|
| `TypeError: open() got an unexpected keyword argument 'metadata_errors'` | `faster-whisper` 内部 `decode_audio` 传给新版 PyAV 的参数已不支持 | 自己用 ffmpeg 解码成 `-f f32le -ac 1 -ar 16000 -`，喂 `np.frombuffer` 给 `transcribe()` |
| 输出是繁体中文 | whisper 的 `zh` 默认偏繁体 | `initial_prompt="以下是普通话简体中文…"` + `opencc` `t2s` 兜底 |
| 字幕比语音稍快 | 时间轴按字符数分配，不是强制对齐 | 训练视频可接受；用户抱怨再用 whisperx 做对齐 |

## HTTP 服务

| 现象 | 原因 | 做法 |
|---|---|---|
| 请求卡住几十秒后 `BrokenPipeError` | handler 里把 body 读了两次，第二次一直等新字节 | 每次请求**只读一次** body；`/api/upload` 走流式，不进内存 |
| 选了克隆音色却跑了默认预置音色 | `start` 收到空 body 时静默用默认配置；并发 start 还会互相覆盖 `job.config` | start 必须校验 body/engine/ref；worker 拿**配置快照**而不是共享对象 |
| `pkill -f "xxx.py --port 8770"` 把自己杀了（返回 -15） | 模式匹配到了执行它的那条 shell 命令行 | 用 `kill <pid>`，或把模式写成 `[x]xx.py` |
| 「新服务起来了」但连不上 | 旧实例还占着端口，新实例绑定失败 | 先 `ss -ltn \| grep <port>` 确认，再启动 |

## URL 抓取

| 现象 | 原因 | 做法 |
|---|---|---|
| 所有公网域名都被判成内网拒绝 | 代理 TUN 用 fake-ip，把域名解析到 `198.18.0.0/15`，`ipaddress.is_private` 为真 | 用显式黑名单（回环/RFC1918/链路本地/CGNAT/保留段），放行 198.18/15 |
| 一个 302 指向 `169.254.169.254` 就去连了云元数据 | `urlopen` 默认自动跟随跳转，逐跳校验没执行 | `build_opener(_StopRedirect)` + 自己循环，每跳调 `check_url` |
| docx/pptx 下载下来当作未知二进制 | `head[:2] == b"PK\x03\x04"`（2 字节比 4 字节）永远为假 | 先截对长度；zip 容器再打开看 `ppt/`/`word/`/`xl/` 目录判具体类型 |
| 缓存里出现半截文件却被当成有效结果 | `startswith("raw.")` 把 `raw.part` 也算进去了 | 排除 `.part`：`f.suffix != ".part"` |
| 自动字幕把同一句拼了两遍 / 英文单词粘在一起 | 滚动字幕是"逐字增长 + 整体上屏"两种形态重复 | 按前缀包含替换、尾部重叠裁剪；拉丁文边界补空格 |

## 库版本

| 现象 | 原因 | 做法 |
|---|---|---|
| `FutureWarning: The 'fitz' API is deprecated` | pymupdf 2.x 弃用 `import fitz` | 用 `import pymupdf`；自检脚本也检查 `pymupdf` 而不是 `fitz` |

## 前端测试（jsdom）

| 现象 | 原因 | 做法 |
|---|---|---|
| 页面脚本报 `Cannot find module 'jsdom'` | `/tmp` 被清理，依赖装的临时目录没了 | 装到持久目录（如 `~/git/myAgents/hermes/cache/scratch/domtest`） |
| `jsdomError: Not implemented: HTMLMediaElement's load()` | jsdom 不实现媒体元素 | 断言只查 `src`/DOM 结构；真播放用浏览器或 `curl -H 'Range: bytes=0-1023'` 验 206 |
| 测试脚本里 `$ is not defined` | `$` 是页面内简写，测试文件作用域没有 | 测试里用自己定义的 `q = s => document.querySelector(s)` |
