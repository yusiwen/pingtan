# 工作区布局与产物

三条独立的工作区，别混：`days/` 给命令行，`jobs/` 给网页服务，`voices/` 是共用的声音素材。

## days/ —— 命令行工作区，一天一集

默认目录 `days/<今天>`（`slidecast.py:resolve_day()`），`-d` 可覆盖；相对路径按仓库根解析。

```
days/2026-12-03/
  materials/          # 你丢进来的原始材料（pdf/docx/pptx/md/txt/视频/音频）
  source.md           # ingest.py 产出：统一纯文本，视频语料带 [mm:ss] 前缀
  material.txt        # extract.py 兼容入口的旧名（与 source.md 等价）
  deck.json           # author.py 产出：页结构 + 每页 notes（notes 就是口播，唯一来源）
  deck.json.prompt.md # --mode llm 时给模型的完整 prompt，排查用
  deck.pptx           # make_deck.py 产出：可手工改，改完直接 build
  build/
    audio/slide-NN.mp3   # make_voice.py：每页一段语音
    timing.json          # make_voice.py：每页时长（累计秒数），决定帧停留
    subs.srt             # make_voice.py：字幕（按字数分配时间轴）
    asr/                 # transcribe.py 的中间产物
    pdf/                 # make_video.py：soffice 转出的 deck.pdf
    png/                 # make_video.py：pdftoppm -r 144 转出的 1920×1080 每页图
    video/               # make_video.py：每页分段 mp4 + concat.txt
  frames/              # make_video.py：抽帧检查用的 png
  out.mp4              # 成片（1920×1080 h264 + aac）
```

写入者/读取者：

| 产物 | 写 | 读 |
|---|---|---|
| `source.md` | `ingest.py` | `author.py` |
| `deck.json` | `author.py`（或人肉改） | `make_deck.py` |
| `deck.pptx` | `make_deck.py` | `make_voice.py` / `make_video.py` |
| `build/audio/*.mp3`、`timing.json`、`subs.srt` | `make_voice.py` | `make_video.py` |
| `build/pdf`、`build/png`、`build/video`、`frames/` | `make_video.py` | 自己 |
| `out.mp4` | `make_video.py` | 人 |

`days/demo/` 是唯一入库的样例，只有两个文件：`deck.json`、`text-课程文案.md`。

## jobs/ —— 网页服务工作区，一任务一目录

```
jobs/<12位十六进制>/
  meta.json           # 状态/进度/配置/结果，服务重启靠它恢复
  uploads/<原文件名>   # 你上传的原始字节（流式落盘，最大 2GB）
  day/                # 结构与 days/<日期> 完全一致，由 slidecast.py run -d 写入
```

任务目录由 `studio_server.py` 管理：上传时创建，`DELETE /api/jobs/<id>` 整目录删除。
`jobs/` 整体不入库（`.gitignore`）。

## voices/ —— 声音素材（命令行与网页共用）

```
voices/
  ref.txt              # 朗读稿（158 字），录音时照着念
  朗读稿.md             # 同上的人读版本（含分行提示）
  me.wav               # 归一化后的整段录音（24k 单声道 pcm16）
  takes/take-<ts>.<ext># 每次上传的原始录音
  refs/clipNN.wav|.txt # 切出的 8–12 秒克隆参考片段 + 逐字文本
  samples/             # /api/preview 的合成试听（按 sha1 缓存）
  CHOICE.json          # 验收结果：{"ref": ..., "ref_text": ..., "accepted_at": ...}
```

`--ref` / `--ref-text-file` 就是从 `CHOICE.json` 抄出来的那一对。

### 参考音频硬门槛（`voice_sample.py` 逐项检查）

| 项 | 要求 | 不达标的后果 |
|---|---|---|
| 原始录音时长 | 25–35 秒 | 太短切不出片段；太长模型判错语速 |
| 切片后 | 8–12 秒 | 超过 12 秒 → 输出 17 字/秒的糊语 |
| SNR | > 18 dB | 底噪被克隆进合成音 |
| 真峰值 | < −1 dBTP | 削波不可修复 |
| 响度 | −20 LUFS | 忽大忽小 |
| 文本 | 与音频**逐字一致** | 文本对不上 → 音色漂移 |

## .gitignore 的红线（不得放宽）

```
/days/**             # 除 days/demo 的两个文件
/jobs/
voices/*.wav|mp3|m4a|amr|flac
voices/takes/ refs/ samples/ CHOICE.json me.wav me-original.*
days/*/materials/    # 可能是公司内部资料
cookies/             # 若后续做 URL 抓取
```
