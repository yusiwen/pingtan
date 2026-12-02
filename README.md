# slidecast · 每晚 · 培训材料 → PPT → 演讲视频

一条命令出片，全本地/免费（edge-tts 不要 key，LibreOffice + ffmpeg 干活）。

```bash
cd ~/git/slidecast

# 1. 把当天的材料丢进去（pdf / docx / pptx / md / txt 都行，可多个）
mkdir -p days/2026-12-03/materials
cp ~/Downloads/第3讲*.pdf days/2026-12-03/materials/

# 2. 抽文本（也可以跳过，直接看原文件）
.venv/bin/python extract.py days/2026-12-03/materials -o days/2026-12-03/material.txt

# 3. 生成 days/2026-12-03/deck.json（用 prompt.md 里的提示词，或直接跟 Hermes 说一句）

# 4. 出片
.venv/bin/python run.py days/2026-12-03 --voice zh-CN-YunxiNeural
# → days/2026-12-03/out.mp4   1920x1080 / 30fps / 带字幕
```

## 组成

| 文件 | 作用 |
|---|---|
| `extract.py` | 材料 → 纯文本（pdf/docx/pptx/html 全吃） |
| `make_deck.py` | `deck.json` → 16:9 PPT，`notes` 写进口播备注 |
| `make_voice.py` | 每页 notes → edge-tts 语音 + `timing.json` + `subs.srt` |
| `make_video.py` | PPT → PDF → 每页 1080p PNG → 按语音时长拼段 → 烧字幕 → mp4 |
| `run.py` | 串起来，每天一条命令 |

## 常用参数

```bash
--voice zh-CN-YunxiNeural      # 男声，偏活泼；女声 zh-CN-XiaoxiaoNeural；新闻腔 zh-CN-YunyangNeural
--rate=-4%                     # 语速（默认 -4%，慢一点更像真人）
--no-subs                      # 不烧字幕，省一次重编码
--skip-voice                   # 只改版式，语音复用（改 deck.json 排版时用）
--pip 我的照片.png             # 右下角小窗（见下方风险提示）
```

`make_deck.py` 单独跑：`.venv/bin/python make_deck.py days/x/deck.json -o x.pptx`，然后
`soffice --headless --convert-to pdf x.pptx` 看效果。

## deck.json 结构

```json
{"title":"Day 3 xxx","subtitle":"副标题","footer":"页脚",
 "slides":[
   {"type":"cover","subtitle":"多行副标题\n汇报人：xxx"},
   {"type":"section","kicker":"PART 01","title":"一、xxx"},
   {"type":"bullets","kicker":"PART 01","title":"标题","bullets":["要点",{"text":"子要点","level":1}],"notes":"口播稿"},
   {"type":"statement","big":"「一句结论」","sub":"补充一行","notes":"口播稿"}
 ]}
```

页码/页脚自动加。**每页 `notes` 就是口播稿**，没 notes 的页会静音 1.2 秒。

## 时长怎么控

中文 TTS 约 4.6 字/秒（`--rate=-4%` 时）。

| 要求 | 口播总字数 | 页数 |
|---|---|---|
| 3 分钟 | ~800 字 | 5–6 |
| 5 分钟 | ~1350 字 | 7–9 |
| 8 分钟 | ~2200 字 | 10–12 |

`make_deck.py` 打完会直接打印估算时长。

## 风险提示

- 字幕时间轴是按字数**按比例估算**的，不是强制对齐；语速慢的句子字幕会略超前。要精准就换 forced-alignment（whisperx 等），一般没必要。
- `--pip` 贴一张静态人像会一眼看出是假的（人不眨眼）。要"开着摄像头"的效果，只有两个诚实选择：真录一段自己，或者干脆不放大窗口 —— 屏幕共享型视频本来就没有人像。
- 如果公司明确要求"本人出镜讲解"，合成视频属于代录，被追问会很尴尬。稳妥用法：拿 `out.mp4` 当**提词器和排版底稿**，自己对着它录一遍（3 倍速都行，10 分钟完事）；或者交 PPT + 合成版，但内容你确实过了一遍。
